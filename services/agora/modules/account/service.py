"""Provisioning, deprovisioning, export and deletion. Callers own the transaction (flush only)."""
from __future__ import annotations

import importlib
import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from agora.core import events, sideeffects
from agora.core.auth import age_passed
from agora.core.bridge import get_chat_bridge
from agora.core.ids import utcnow
from agora.core.models import Group, GroupMember, User

from .models import AccountProvisioning

log = logging.getLogger("agora.account")
PROVISION_KIND = "account.provision"


def _short(exc: Exception) -> str:
    return f"{type(exc).__name__}: {str(exc)[:200]}"


AWAITING_AGE = "awaiting_age"  # no chat account before the sign-up age check (third-pass audit N5)


def _find_provisioning(db: Session, user_id: str, lock: bool = False) -> AccountProvisioning | None:
    stmt = select(AccountProvisioning).where(AccountProvisioning.user_id == user_id)
    return db.execute(stmt.with_for_update() if lock else stmt).scalar_one_or_none()


def get_provisioning(db: Session, user_id: str, lock: bool = False) -> AccountProvisioning:
    """The member's provisioning row, created on first use. Safe under concurrency: a brand-new member's first
    requests often arrive together (GET /account/me, the user.created handler, the REGISTER webhook); the loser of
    the insert race reads the winner's row instead of failing with a unique-constraint error (500)."""
    row = _find_provisioning(db, user_id, lock)
    if row is not None:
        return row
    row = AccountProvisioning(user_id=user_id)
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError:
        existing = _find_provisioning(db, user_id, lock)
        if existing is None:
            raise
        return existing
    return row


def provision_user(db: Session, user_id: str) -> AccountProvisioning | None:
    """Create the missing chat account and record the feed link state. Idempotent: ids already stored are kept.

    Never raises: failures are stored on the provisioning row and `retry_failed` picks them up.
    """
    user = db.get(User, user_id)
    if user is None:
        return None
    prov = get_provisioning(db, user_id, lock=True)  # row lock: a retry and the after-commit run never both create
    if user.is_agent or user.status in ("banned", "deleted"):
        prov.zulip_status = prov.mastodon_status = "skipped"  # agents act through bots, not accounts
        db.flush()
        return prov
    if not age_passed(user) and not user.zulip_user_id:
        # The chat account is created only once the sign-up age check is passed (user.age_checked re-queues this).
        prov.zulip_status, prov.zulip_error = AWAITING_AGE, ""
        db.flush()
        return prov
    prov.attempts += 1
    prov.last_attempt_at = utcnow()
    email = user.email or f"{user.id}@users.agora.invalid"
    name = user.display_name or email.split("@")[0]
    if not user.zulip_user_id:
        try:
            user.zulip_user_id = get_chat_bridge().create_user(email, name)
            prov.zulip_status, prov.zulip_error = "ok", ""
            _join_group_channels(db, user)
        except Exception as exc:  # noqa: BLE001
            prov.zulip_status, prov.zulip_error = "failed", _short(exc)
            log.warning("zulip provisioning failed for %s", user_id)
    else:
        prov.zulip_status, prov.zulip_error = "ok", ""
    # Feed engine: the account is created by the engine at the member's first single sign-on and linked through
    # its OAuth consent (feedlink.py); Agora no longer creates it (LIVE-002). Until then the feed is "not linked".
    if user.mastodon_account_id:
        prov.mastodon_status, prov.mastodon_error = "ok", ""
    else:
        prov.mastodon_status, prov.mastodon_error = "not_linked", ""
    db.flush()
    return prov


def _join_group_channels(db: Session, user: User) -> None:
    """Groups joined before the chat account existed skipped the channel; add the new account now (review #16)."""
    rows = db.execute(select(Group.zulip_channel_id).join(GroupMember, GroupMember.group_id == Group.id).where(
        GroupMember.user_id == user.id, Group.zulip_channel_id.is_not(None), Group.status != "archived")).scalars().all()
    for channel_id in rows:
        try:
            get_chat_bridge().add_channel_members(channel_id, [user.zulip_user_id])
        except Exception:  # noqa: BLE001
            log.warning("could not add %s to a group channel after provisioning", user.id)


def retry_failed(db: Session) -> int:
    rows = db.execute(select(AccountProvisioning).where(
        (AccountProvisioning.zulip_status.in_(["pending", "failed"])) | (AccountProvisioning.mastodon_status.in_(["pending", "failed"])))).scalars().all()
    for row in rows:
        provision_user(db, row.user_id)
    return len(rows)


def deactivate_everywhere(db: Session, user: User) -> list[str]:
    """Ban, suspend or deactivate on both engines (audit C6). No engine call happens here: remote.sync queues one
    convergence row per engine that runs after commit, is retried until it succeeds and applies the account's
    status at run time. Errors never block the safety action; `remote.status` reports when the engines caught up."""
    from . import remote

    return remote.sync(db, user)


def reactivate_everywhere(db: Session, user: User) -> list[str]:
    """Unban / reactivate on both engines, through the same convergence rows as deactivate_everywhere."""
    from . import remote

    return remote.sync(db, user)


def ban(db: Session, user_id: str, reason: str, by: str | None) -> User | None:
    user = db.get(User, user_id)
    if user is None or user.status == "deleted":
        return None
    user.status = "banned"
    db.flush()
    events.publish(db, "user.banned", {"user_id": user_id, "reason": reason, "by": by})  # handlers.py applies it on both servers
    return user


def unban(db: Session, user_id: str, by: str | None) -> User | None:
    user = db.get(User, user_id)
    if user is None or user.status != "banned":
        return None
    user.status = "active"
    db.flush()
    events.publish(db, "user.unbanned", {"user_id": user_id, "by": by})
    return user


def delete_account(db: Session, user_id: str, source: str = "member") -> bool:
    """Start a tracked erasure (erasure.py): the account is unusable at once; module data is erased step by step in
    savepoints; chat scrub, feed deletion and Keycloak deletion run through the outbox. True if it was started."""
    from . import erasure

    return erasure.start(db, user_id, source) is not None


def enqueue_provisioning(db: Session, user_id: str) -> None:
    """First sign-in (audit H2): record a pending provisioning row and queue the chat-account creation on the
    side-effect outbox, so the auth dependency never waits on the chat engine. `retry_failed` (worker job
    account.retry_provisioning) still picks up anything left pending or failed."""
    get_provisioning(db, user_id)
    user = db.get(User, user_id)
    if user is not None and not user.is_agent and not age_passed(user):
        return  # nothing to create yet: handlers.on_age_checked queues this once the age check is passed
    sideeffects.enqueue(db, PROVISION_KIND, {"user_id": user_id}, key=f"{PROVISION_KIND}:{user_id}")


def user_summary(user: User) -> dict[str, Any]:
    return {"user_id": user.id, "email": user.email, "display_name": user.display_name, "orcid": user.orcid, "status": user.status,
            "zulip_user_id": user.zulip_user_id, "mastodon_account_id": user.mastodon_account_id,
            "adult_confirmed": user.adult_confirmed, "age_checked": user.age_checked or user.adult_confirmed, "is_admin": user.is_admin, "is_agent": user.is_agent,
            "owner_user_id": user.owner_user_id, "created_at": user.created_at}


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    """Own data for the export: identity map, group memberships, provisioning."""
    user = db.get(User, user_id)
    if user is None:
        return {}
    prov = get_provisioning(db, user_id)
    memberships = db.execute(select(GroupMember).where(GroupMember.user_id == user_id)).scalars().all()
    return {"user": user_summary(user),
            "group_memberships": [{"group_id": m.group_id, "role": m.role, "joined_at": m.joined_at, "left_at": m.left_at} for m in memberships],
            "provisioning": {"zulip": prov.zulip_status, "mastodon": prov.mastodon_status}}


def collect_export(db: Session, user_id: str) -> dict[str, Any]:
    """Ask every module that exposes `api.export_user_data(db, user_id)`. A failing module is reported, not fatal.

    Audit M6: only a module that has no `api.py` at all is skipped. An `api.py` that exists but fails to import
    (a missing nested dependency, a syntax error) is recorded in `errors`, and `complete` is False whenever any
    module failed, so a partial export never looks whole."""
    from agora.main import discover_modules

    out: dict[str, Any] = {}
    errors: dict[str, str] = {}
    for name in discover_modules():
        probe = f"agora.modules.{name}.api"
        try:
            api = importlib.import_module(probe)
        except ModuleNotFoundError as exc:
            if exc.name in (probe, f"agora.modules.{name}"):  # this module has no api.py: nothing to export
                continue
            errors[name] = _short(exc)
            continue
        except Exception as exc:  # noqa: BLE001 - a broken api.py is an incomplete export, not a missing module
            errors[name] = _short(exc)
            continue
        fn = getattr(api, "export_user_data", None)
        if fn is None:
            continue
        try:
            out[name] = fn(db, user_id)
        except Exception as exc:  # noqa: BLE001
            errors[name] = _short(exc)
    return {"exported_at": utcnow(), "user_id": user_id, "modules": out, "errors": errors, "complete": not errors}
