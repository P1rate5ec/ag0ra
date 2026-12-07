"""Functions other modules may call."""
from __future__ import annotations

from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import service as S
from .models import BusinessInterest, BusinessIntro, BusinessOptIn, BusinessOrg, BusinessSeat


def orgs_of(db: Session, user_id: str) -> list[dict[str, Any]]:
    """Organisations where the user holds an accepted seat: [{slug, name, kind, role}]."""
    return [{k: o[k] for k in ("slug", "name", "kind", "role")} for o in S.my_orgs(db, user_id) if o["accepted"]]


def is_business_seat(db: Session, user_id: str) -> bool:
    return bool(orgs_of(db, user_id))


def accepts_intros(db: Session, user_id: str, category: str) -> bool:
    """For the member's own UI only. Never expose this to organisations."""
    row = db.scalar(select(BusinessOptIn).where(BusinessOptIn.user_id == user_id))
    return bool(row and not row.paused and category in row.categories)


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    from . import outreach as O
    return {"orgs": S.my_orgs(db, user_id), **O.my_activity(db, user_id)}


def erase_user(db: Session, user_id: str) -> None:
    """Called on user.deleted: drop consent, hands, intros and seats; suspend orgs left without an owner."""
    db.execute(delete(BusinessOptIn).where(BusinessOptIn.user_id == user_id))
    db.execute(delete(BusinessInterest).where(BusinessInterest.user_id == user_id))
    db.execute(delete(BusinessIntro).where(BusinessIntro.user_id == user_id))
    owned = [s.org_id for s in db.scalars(select(BusinessSeat).where(BusinessSeat.user_id == user_id,
                                                                    BusinessSeat.role == "owner"))]
    db.execute(delete(BusinessSeat).where(BusinessSeat.user_id == user_id))
    for org_id in owned:
        if not db.scalar(select(BusinessSeat.id).where(BusinessSeat.org_id == org_id, BusinessSeat.role == "owner")):
            org = db.get(BusinessOrg, org_id)
            if org is not None:
                org.status = "suspended"
    db.flush()
