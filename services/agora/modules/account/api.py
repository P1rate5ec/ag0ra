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
    """Immediate deletion (no grace period)."""
    return service.delete_account(db, user_id)


def privacy_prefs(db: Session, user_id: str) -> dict[str, bool]:
    """{discoverable_by_email, search_engine_indexing, show_online_status, read_receipts} (defaults when unset)."""
    return lifecycle.privacy_prefs(db, user_id)


def perform_due_deletions(db: Session, now=None) -> dict[str, int]:
    """Job: delete accounts whose 30-day grace period has ended."""
    return lifecycle.perform_due_deletions(db, now=now)


PERIODIC_JOBS = [("account.perform_due_deletions", perform_due_deletions, 3600)]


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
