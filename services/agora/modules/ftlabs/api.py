"""Functions other modules may call. See README.md."""
from __future__ import annotations

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from . import service
from .models import Card, DataSource, Engagement, Handover, LabStaff, TrainingJob
from .training import estimate, validate_spec  # noqa: F401 - re-export


def engagement_summary(db: Session, engagement_id: str) -> dict | None:
    """Full engagement record (descriptors, cards, evals, hand-over). Caller checks access."""
    e = db.get(Engagement, engagement_id)
    return service.engagement_dict(db, e) if e else None


def export_user_data(db: Session, user_id: str) -> dict:
    engs = db.execute(select(Engagement).where(or_(Engagement.requested_by == user_id,
                                                   Engagement.agreed_by == user_id))).scalars()
    srcs = db.execute(select(DataSource).where(DataSource.added_by == user_id)).scalars()
    staff = db.execute(select(LabStaff).where(LabStaff.user_id == user_id)).scalars()
    return {"engagements": [{"id": e.id, "group_id": e.group_id, "status": e.status, "goal": e.goal} for e in engs],
            "data_sources": [{"id": s.id, "descriptor": s.descriptor, "licence": s.licence, "consent": s.consent}
                             for s in srcs],
            "lab_staff": [{"lab_id": s.lab_id, "title": s.title} for s in staff]}


def delete_user_data(db: Session, user_id: str) -> None:
    """Engagement records belong to the group (consent records are kept as evidence, author anonymised)."""
    db.execute(update(Engagement).where(Engagement.requested_by == user_id).values(requested_by="deleted"))
    db.execute(update(Engagement).where(Engagement.agreed_by == user_id).values(agreed_by="deleted"))
    db.execute(update(DataSource).where(DataSource.added_by == user_id).values(added_by="deleted"))
    db.execute(update(Card).where(Card.author_id == user_id).values(author_id="deleted"))
    db.execute(update(TrainingJob).where(TrainingJob.submitted_by == user_id).values(submitted_by="deleted"))
    db.execute(update(Handover).where(Handover.recorded_by == user_id).values(recorded_by="deleted"))
    for s in db.execute(select(LabStaff).where(LabStaff.user_id == user_id)).scalars():
        db.delete(s)
    for src in db.execute(select(DataSource)).scalars():
        if (src.consent or {}).get("by") == user_id:
            src.consent = {**src.consent, "by": "deleted"}
