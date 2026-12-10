"""Functions other modules may call."""
from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_adult_human, require_member_human
from agora.core.db import get_db

from . import lifecycle, service
from .service import export_user_data  # noqa: F401  (the account module exports its own data too)


def provision_user(db: Session, user_id: str) -> None:
    service.provision_user(db, user_id)


def ban_user(db: Session, user_id: str, reason: str = "", by: str | None = None) -> bool:
    return service.ban(db, user_id, reason, by) is not None


def unban_user(db: Session, user_id: str, by: str | None = None) -> bool:
    return service.unban(db, user_id, by) is not None


def delete_account(db: Session, user_id: str) -> bool:
    """Immediate deletion (no grace period): starts the tracked erasure (see erasure_status)."""
    return service.delete_account(db, user_id)


def privacy_prefs(db: Session, user_id: str) -> dict[str, bool]:
    """{discoverable_by_email, search_engine_indexing, show_online_status, read_receipts} (defaults when unset)."""
    return lifecycle.privacy_prefs(db, user_id)


def perform_due_deletions(db: Session, now=None) -> dict[str, int]:
    """Job: delete accounts whose 30-day grace period has ended."""
    return lifecycle.perform_due_deletions(db, now=now)


def retry_erasures(db: Session, now=None) -> dict[str, int]:
    """Job: push unfinished account erasures forward (failed module steps, dead outbox steps)."""
    from . import erasure

    return erasure.retry_all(db)


def purge_age_refusals(db: Session, now=None) -> dict[str, int]:
    """Job: delete expired under-13 refusal markers (agegate.py)."""
    from . import agegate

    return agegate.purge_refusals(db, now)


def erasure_status(db: Session, user_id: str) -> dict | None:
    """The tracked erasure of `user_id` ({erasure_id, status, deleted, steps...}), or None if none was started."""
    from . import erasure

    er = erasure.for_user(db, user_id)
    return erasure.describe(db, er, staff=True) if er is not None else None


def reconcile_engines(db: Session, now=None) -> dict[str, int]:
    """Job: re-queue engine ban/deactivate/reactivate calls that gave up (remote.py), until the engines converge."""
    from . import remote

    return remote.reconcile(db)


def engine_status(db: Session, user_id: str) -> dict:
    """Whether the chat and feed engines match the account's status yet ({"chat", "feed", "in_sync"})."""
    from . import remote

    return remote.status(db, user_id)


def reconcile_member_roles(db: Session, now=None) -> dict[str, int]:
    """Job: backfill / re-queue the engine sign-in role (membership.py, third-pass N1)."""
    from . import membership

    return membership.reconcile_roles(db)


def reconcile_feed_privacy(db: Session, now=None) -> dict[str, int]:
    """Job: re-apply younger members' locked, not-discoverable feed settings and follower clean-up (N8)."""
    from . import membership

    return membership.reconcile_feed_privacy(db)


def sweep_feed_orphans(db: Session, now=None) -> dict:
    """Job: suspend feed accounts that belong to no eligible member (N1 backstop; AGORA_FEED_ORPHAN_SWEEP)."""
    from . import membership

    return membership.sweep_feed_orphans(db)


RETRY_COOLDOWN_SECONDS = 30


def chat_provisioning(db: Session, user_id: str) -> dict:
    """The member's chat account, for the Chats screen: {"status": ready|pending|failed|unavailable, "attempts",
    "last_attempt_at"}. Read only; never returns the stored error text (it can name engine details)."""
    from sqlalchemy import select

    from agora.core.models import User

    from .models import AccountProvisioning

    user = db.get(User, user_id)
    row = db.execute(select(AccountProvisioning).where(AccountProvisioning.user_id == user_id)).scalar_one_or_none()
    at = row.last_attempt_at.isoformat() if row is not None and row.last_attempt_at else None
    base = {"attempts": row.attempts if row is not None else 0, "last_attempt_at": at}
    if user is None or user.is_agent or user.status in ("banned", "deleted"):
        return {"status": "unavailable", **base}
    if user.zulip_user_id:
        return {"status": "ready", **base}
    return {"status": "failed" if row is not None and row.zulip_status == "failed" else "pending", **base}


def retry_chat_provisioning(db: Session, user_id: str) -> dict:
    """Member-triggered retry: queue the chat-account creation on the outbox (runs after commit; deduplicated while
    one is pending). Refused for 30 s after the last attempt. {"queued": bool, "retry_after": seconds}."""
    from datetime import UTC

    from agora.core.ids import utcnow

    cur = chat_provisioning(db, user_id)
    if cur["status"] not in ("pending", "failed"):
        return {"queued": False, "retry_after": 0}
    if cur["last_attempt_at"]:
        from datetime import datetime

        last = datetime.fromisoformat(cur["last_attempt_at"])
        last = last if last.tzinfo else last.replace(tzinfo=UTC)
        wait = RETRY_COOLDOWN_SECONDS - int((utcnow() - last).total_seconds())
        if wait > 0:
            return {"queued": False, "retry_after": wait}
    service.enqueue_provisioning(db, user_id)
    return {"queued": True, "retry_after": 0}


PERIODIC_JOBS = [("account.perform_due_deletions", perform_due_deletions, 3600),
                 ("account.retry_erasures", retry_erasures, 900),
                 ("account.purge_age_refusals", purge_age_refusals, 3600),
                 ("account.reconcile_engines", reconcile_engines, 900),
                 ("account.reconcile_member_roles", reconcile_member_roles, 3600),
                 ("account.reconcile_feed_privacy", reconcile_feed_privacy, 86400),
                 ("account.sweep_feed_orphans", sweep_feed_orphans, 300)]  # 300 s: younger members' hold (membership.py 4)


# --- Age gates (the founder 2026-12-06: open from age 13, paid/money/contract features 18+, no age advertised) ---------
# `MemberHuman` / `Member`: anyone who passed the one-time sign-up age check (13+). Use for social and member actions:
# connect requests, groups, posting, DMs, help requests. `AdultHuman` / `Adult`: members 18 or older. Use ONLY for
# paid features, payments, escrow, deals, contracts and payouts. "...Human" = an AI agent may never take the action;
# without it an agent may act for its owner (judged by the owner's flags).
AGE_CHECK_DETAIL = "finish the age check first (POST /v1/account/confirm-age)"
ADULT_DETAIL = "this feature is for members 18 or older"


def _owner(db: Session, user_id: str):
    from agora.core.models import User

    u = db.get(User, user_id)
    if u is not None and u.is_agent:
        u = db.get(User, u.owner_user_id) if u.owner_user_id else None
    return u


def is_member(db: Session, user_id: str) -> bool:
    """True when the member passed the age check (13+); for an AI agent, when its owner did."""
    u = _owner(db, user_id)
    return bool(u is not None and (u.age_checked or u.adult_confirmed))


def is_adult(db: Session, user_id: str) -> bool:
    """True when the member is 18 or older; for an AI agent, when its owner is."""
    u = _owner(db, user_id)
    return bool(u is not None and u.adult_confirmed)


def require_member(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> Principal:
    if not is_member(db, p.user_id):
        raise HTTPException(status_code=403, detail=AGE_CHECK_DETAIL)
    return p


def require_adult(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> Principal:
    if not is_member(db, p.user_id):
        raise HTTPException(status_code=403, detail=AGE_CHECK_DETAIL)
    if not is_adult(db, p.user_id):
        raise HTTPException(status_code=403, detail=ADULT_DETAIL)
    return p


MemberHuman = Annotated[Principal, Depends(require_member_human)]
Member = Annotated[Principal, Depends(require_member)]
AdultHuman = Annotated[Principal, Depends(require_adult_human)]
Adult = Annotated[Principal, Depends(require_adult)]


def handle_keycloak_event(db: Session, body: dict) -> dict:
    """Handle one Keycloak user event (the webhook body / an admin-API event representation): REGISTER, DELETE_ACCOUNT,
    and LOGIN / credential events relayed as account.keycloak_event. The security module's event poller calls this."""
    from .router import handle_keycloak_event as handle

    return handle(db, body)
