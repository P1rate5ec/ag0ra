"""Functions other modules may call."""
from __future__ import annotations

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from . import service
from .models import GrantAccess, GrantApplication, GrantDoc, GrantLoan


def export_user_data(db: Session, user_id: str) -> dict:
    """Own applications (metadata and ciphertext as stored), loans on either side, own access log."""
    apps = db.execute(select(GrantApplication).where(GrantApplication.lender_id == user_id)).scalars().all()
    docs = db.execute(select(GrantDoc).where(GrantDoc.application_id.in_([a.id for a in apps]))).scalars().all() if apps else []
    loans = db.execute(select(GrantLoan).where(or_(GrantLoan.lender_id == user_id, GrantLoan.borrower_id == user_id))).scalars().all()
    log = db.execute(select(GrantAccess).where(GrantAccess.user_id == user_id)).scalars().all()
    return {"applications": [service.app_meta(db, a, own=True) for a in apps],
            "documents": [{"application_id": d.application_id, "part": d.part, "ciphertext": d.ciphertext, "nonce": d.nonce,
                           "owner_wrapped_key": d.owner_wrapped_key, "sha256": d.sha256} for d in docs],
            "loans": [{"id": x.id, "role": "lender" if x.lender_id == user_id else "borrower", "state": service.loan_state(x),
                       "part": x.part, "watermark_id": x.watermark_id} for x in loans],
            "my_access_log": [{"loan_id": r.loan_id, "action": r.action, "at": r.at.isoformat()} for r in log]}


def delete_user_data(db: Session, user_id: str) -> None:
    for a in db.execute(select(GrantApplication).where(GrantApplication.lender_id == user_id)).scalars().all():
        service.withdraw(db, a)
    for loan in db.execute(select(GrantLoan).where(GrantLoan.borrower_id == user_id)).scalars().all():
        loan.status, loan.message, loan.wrapped_key = "revoked", "", None
    db.flush()
