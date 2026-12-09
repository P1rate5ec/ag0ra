"""Tracked account erasure (audit H4). Callers own the transaction (flush only).

`start(db, user_id, source)` marks the account deleted (it can no longer sign in), records an `account_erasures` row
and one `account_erasure_steps` row per step, then:
- runs every module's `user.deleted` handler in ITS OWN savepoint: a failing module rolls back only its own work and
  is recorded as `failed` (exception class only), never aborting the rest or silently passing;
- scrubs the Agora user row (email, name, ORCID);
- enqueues the network steps on the side-effect outbox, so they run after commit and are retried:
  `chat.scrub` (rename, tombstone email, optional message deletion, deactivate), `feed.delete` (delete the feed
  account) and `keycloak.delete` (delete the sign-in identity through the admin API).
The erasure is `complete` only when every step is `done` (or `skipped`: a handler that no longer exists). The worker
job `account.retry_erasures` re-runs failed module steps and re-enqueues network steps whose outbox row died.
Message deletion in chat is off by default; AGORA_ERASURE_DELETE_CHAT_MESSAGES=1 turns it on (policy decision).
"""
from __future__ import annotations

import logging
import os
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from agora.core import events, sideeffects
from agora.core.ids import utcnow
from agora.core.models import User

from .models import AccountErasure, AccountErasureStep

log = logging.getLogger("agora.account.erasure")
NETWORK_KIND = "account.erasure_step"
NETWORK_STEPS = ("chat.scrub", "feed.delete", "keycloak.delete")
FINISHED = ("done", "skipped")


def _handler_names() -> dict[str, Any]:
    out: dict[str, Any] = {}
    for fn in events.handlers_for("user.deleted"):
        base = f"{getattr(fn, '__module__', '?')}:{getattr(fn, '__qualname__', repr(fn))}"[:190]
        name, n = base, 1
        while name in out:
            n += 1
            name = f"{base}#{n}"
        out[name] = fn
    return out


def _aware(dt: datetime | None) -> datetime | None:
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=UTC)


def get(db: Session, erasure_id: str) -> AccountErasure | None:
    return db.get(AccountErasure, erasure_id)


def for_user(db: Session, user_id: str) -> AccountErasure | None:
    return db.scalar(select(AccountErasure).where(AccountErasure.user_id == user_id))


def _steps(db: Session, erasure_id: str) -> list[AccountErasureStep]:
    return list(db.scalars(select(AccountErasureStep).where(AccountErasureStep.erasure_id == erasure_id)
                           .order_by(AccountErasureStep.kind, AccountErasureStep.step)))


def start(db: Session, user_id: str, source: str = "member") -> AccountErasure | None:
    """Begin erasing `user_id`. Returns None if the user does not exist or was already deleted."""
    user = db.get(User, user_id)
    if user is None or user.status == "deleted":
        return None
    # Conditional update: of two concurrent deletions exactly one starts the erasure.
    res = db.execute(update(User).where(User.id == user_id, User.status != "deleted").values(status="deleted")
                     .execution_options(synchronize_session=False))
    if res.rowcount != 1:  # type: ignore[attr-defined]
        return None
    db.refresh(user)
    er = AccountErasure(user_id=user_id, source=source, status="in_progress")
    db.add(er)
    db.flush()
    handlers = _handler_names()
    for name in handlers:
        db.add(AccountErasureStep(erasure_id=er.id, step=name, kind="module"))
    for step in NETWORK_STEPS:
        db.add(AccountErasureStep(erasure_id=er.id, step=step, kind="network"))
    db.flush()
    for row in _steps(db, er.id):
        if row.kind == "module":
            _run_module_step(db, row, handlers.get(row.step), user_id)
    email = user.email  # kept (sealed) only for the feed lookup of an account the member never linked (N1)
    user.email, user.display_name, user.orcid = None, "Deleted user", None
    db.flush()
    for row in _steps(db, er.id):
        if row.kind == "network":
            _start_network_step(db, er, row, user, email=email)
    _maybe_complete(db, er)
    return er


def _run_module_step(db: Session, row: AccountErasureStep, fn: Any, user_id: str) -> None:
    if fn is None:
        row.status, row.error = "skipped", "handler not registered"
        return
    row.attempts += 1
    try:
        with db.begin_nested():
            fn(db, {"type": "user.deleted", "user_id": user_id})
    except Exception as exc:  # noqa: BLE001 - recorded on the step and retried by the job
        row.status, row.error = "failed", type(exc).__name__[:200]
        log.error("erasure step %s failed (%s)", row.step, row.error)
        return
    row.status, row.error, row.done_at = "done", "", utcnow()


FEED_LOOKUP = "lookup"


def _target(user: User | None, step: str, email: str | None = None) -> str | None:
    """The engine id a network step acts on. These ids stay on the scrubbed user row (they are not personal data
    by themselves and keep inbound engine events attributable to "Deleted user"). A feed account the member never
    linked is found by exact e-mail when the step runs (FEED_LOOKUP, third-pass N1)."""
    if user is None:
        return None
    if step == "feed.delete" and not user.mastodon_account_id and email and not user.is_agent:
        return FEED_LOOKUP
    return {"chat.scrub": user.zulip_user_id, "feed.delete": user.mastodon_account_id,
            "keycloak.delete": user.keycloak_sub}.get(step)


def _start_network_step(db: Session, er: AccountErasure, row: AccountErasureStep, user: User | None,
                        email: str | None = None, sealed_email: str | None = None) -> None:
    if sealed_email and not email:
        from agora.core.crypto import open_secret

        email = open_secret(sealed_email)
    needed = _target(user, row.step, email)
    if not needed:
        row.status, row.done_at, row.error = "done", utcnow(), "nothing to delete"
        return
    if row.step == "keycloak.delete" and er.source == "keycloak":
        row.status, row.done_at, row.error = "done", utcnow(), "deleted in Keycloak first"
        return
    payload = {"erasure_id": er.id, "step": row.step, "target": needed}
    if needed == FEED_LOOKUP:
        from agora.core.crypto import seal_secret

        payload["email_sealed"] = seal_secret(email or "")  # encrypted at rest; done rows are purged after retention
    row.attempts += 1
    row.side_effect_id = sideeffects.enqueue(db, NETWORK_KIND, payload, key=f"erasure:{er.id}:{row.step}")


def _maybe_complete(db: Session, er: AccountErasure) -> None:
    if er.status == "complete":
        return
    db.flush()
    if not all(s.status in FINISHED for s in _steps(db, er.id)):
        return
    # Conditional: the outbox runner and the retry job may finish the last step at the same time; exactly one of
    # them completes the erasure and publishes account.erased.
    res = db.execute(update(AccountErasure).where(AccountErasure.id == er.id, AccountErasure.status != "complete")
                     .values(status="complete", completed_at=utcnow()).execution_options(synchronize_session=False))
    db.refresh(er)
    if res.rowcount == 1:  # type: ignore[attr-defined]
        events.publish(db, "account.erased", {"user_id": er.user_id, "erasure_id": er.id})


def mark_network_done(db: Session, erasure_id: str, step: str, note: str = "") -> None:
    row = db.scalar(select(AccountErasureStep).where(AccountErasureStep.erasure_id == erasure_id,
                                                     AccountErasureStep.step == step))
    er = db.get(AccountErasure, erasure_id)
    if row is None or er is None:
        return
    row.status, row.done_at, row.error = "done", utcnow(), note[:200]
    db.flush()
    _maybe_complete(db, er)


def run_network_step(db: Session, payload: dict[str, Any]) -> None:
    """Outbox handler body: perform one network step (idempotent), then record it. Raises to be retried."""
    step, target = str(payload["step"]), str(payload["target"])
    note = ""
    if step == "chat.scrub":
        from agora.core.bridge import get_chat_bridge

        chat = get_chat_bridge()
        scrub = getattr(chat, "scrub_user", None)
        if scrub is not None:
            from agora.modules.bridge.zulip_client import tombstone_email

            res = scrub(target, tombstone=tombstone_email(target), delete_messages=delete_chat_messages())
            note = "" if res.get("email_changed") else "email not changed"
        else:  # bridges without scrub support: rename and deactivate
            chat.update_profile(target, {"full_name": "Deleted user"})
            chat.deactivate_user(target)
    elif step == "feed.delete":
        from agora.core.bridge import get_social_bridge

        social = get_social_bridge()
        if target == FEED_LOOKUP:
            note = _delete_unlinked_feed(social, payload)
        else:
            social.delete_account(target)
    elif step == "keycloak.delete":
        from agora.modules.security import keycloak

        keycloak.get_admin().delete_user(target)
    else:
        raise ValueError("unknown erasure step")
    mark_network_done(db, str(payload["erasure_id"]), step, note)


def _delete_unlinked_feed(social: Any, payload: dict[str, Any]) -> str:
    from agora.core.crypto import open_secret

    finder = getattr(social, "find_accounts", None)
    email = open_secret(str(payload.get("email_sealed") or "")) or ""
    if finder is None:
        return "feed lookup unsupported"
    found = finder(email=email) if email else []
    for a in found:
        social.delete_account(str(a["id"]))
    return f"unlinked feed accounts deleted: {len(found)}" if found else "no feed account"


def delete_chat_messages() -> bool:
    return os.environ.get("AGORA_ERASURE_DELETE_CHAT_MESSAGES", "").strip().lower() in ("1", "true", "yes")


def retry(db: Session, er: AccountErasure) -> None:
    """Re-run failed module steps; re-enqueue network steps whose outbox row is dead or gone."""
    if er.status == "complete":
        return
    handlers = _handler_names()
    for row in _steps(db, er.id):
        if row.kind == "module" and row.status == "failed":
            _run_module_step(db, row, handlers.get(row.step), er.user_id)
        elif row.kind == "network" and row.status == "pending":
            se = db.get(sideeffects.SideEffect, row.side_effect_id) if row.side_effect_id else None
            if se is None or se.status == "dead":
                sealed = (se.payload or {}).get("email_sealed") if se is not None else None
                _start_network_step(db, er, row, db.get(User, er.user_id), sealed_email=sealed)
            elif se.status == "done":  # the call succeeded but recording it did not
                row.status, row.done_at = "done", utcnow()
    db.flush()
    _maybe_complete(db, er)


def retry_all(db: Session) -> dict[str, int]:
    """Job (15 min): push every unfinished erasure forward."""
    rows = list(db.scalars(select(AccountErasure).where(AccountErasure.status == "in_progress")))
    for er in rows:
        retry(db, er)
    return {"in_progress": sum(1 for er in rows if er.status != "complete"),
            "completed": sum(1 for er in rows if er.status == "complete")}


def _network_retrying(db: Session, row: AccountErasureStep) -> bool:
    se = db.get(sideeffects.SideEffect, row.side_effect_id) if row.side_effect_id else None
    return se is not None and (se.attempts > 0 or se.status == "dead")


def describe(db: Session, er: AccountErasure, *, staff: bool = False) -> dict[str, Any]:
    """Status for the member's receipt (no personal data) or for staff (adds the user id and error classes)."""
    steps = []
    for s in _steps(db, er.id):
        item: dict[str, Any] = {"step": s.step if staff or s.kind == "network" else s.step.split(":")[0],
                                "kind": s.kind, "status": s.status}
        if staff:
            item.update(attempts=s.attempts, error=s.error)
            if s.side_effect_id:
                se = db.get(sideeffects.SideEffect, s.side_effect_id)
                if se is not None:
                    item.update(outbox_status=se.status, outbox_attempts=se.attempts, outbox_error=se.last_error)
        steps.append(item)
    done_at = _aware(er.completed_at)
    failing = any(s["status"] == "failed" for s in steps) or any(
        _network_retrying(db, s) for s in _steps(db, er.id) if s.kind == "network" and s.status == "pending")
    # "deleting" -> "deleting_with_errors" (a step failed and is being retried) -> "complete": "deleted" is true
    # only once every step finished (Kimi C6).
    phase = "complete" if er.status == "complete" else ("deleting_with_errors" if failing else "deleting")
    out: dict[str, Any] = {"erasure_id": er.id, "status": er.status, "phase": phase, "deleted": er.status == "complete",
                           "requested_at": (_aware(er.created_at) or utcnow()).isoformat(),
                           "completed_at": done_at.isoformat() if done_at else None,
                           "steps_total": len(steps), "steps_done": sum(1 for s in steps if s["status"] in FINISHED),
                           "steps": steps}
    if staff:
        out.update(user_id=er.user_id, source=er.source)
    return out
