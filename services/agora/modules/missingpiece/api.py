"""Functions other modules may call."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import replicate, service
from .models import (
    MPPing,
    MPRequest,
    MPSettings,
    Opportunity,
    ReplicationChallenge,
    ReplicationResult,
    TeamInvite,
)


def badges_for(db: Session, subject_kind: str, subject_id: str) -> list[str]:
    """Reproducibility badges for a post / paper / registry record, e.g. ["reproducible"]."""
    return replicate.subject_badges(db, subject_kind, subject_id)


def widen_due(db: Session, now: datetime | None = None) -> int:
    """For a scheduler: ping the next batch for unanswered requests. Returns number of requests widened."""
    return service.widen_due(db, now)


def export_user_data(db: Session, user_id: str) -> dict:
    def rows(model, col):
        return [{c.name: getattr(r, c.name) for c in model.__table__.columns}
                for r in db.execute(select(model).where(col == user_id)).scalars().all()]

    return {
        "requests": rows(MPRequest, MPRequest.author_id),
        "pings_received": rows(MPPing, MPPing.user_id),
        "settings": rows(MPSettings, MPSettings.user_id),
        "opportunities": rows(Opportunity, Opportunity.poster_id),
        "team_invites": rows(TeamInvite, TeamInvite.user_id),
        "replication_challenges": rows(ReplicationChallenge, ReplicationChallenge.owner_id),
        "replication_results": rows(ReplicationResult, ReplicationResult.user_id),
    }


def delete_user_data(db: Session, user_id: str) -> None:
    req_ids = list(db.execute(select(MPRequest.id).where(MPRequest.author_id == user_id)).scalars().all())
    if req_ids:
        db.execute(delete(MPPing).where(MPPing.request_id.in_(req_ids)))
        db.execute(delete(MPRequest).where(MPRequest.id.in_(req_ids)))
    db.execute(delete(MPPing).where(MPPing.user_id == user_id))
    db.execute(delete(MPSettings).where(MPSettings.user_id == user_id))
    db.execute(delete(TeamInvite).where(TeamInvite.user_id == user_id))
    db.execute(delete(ReplicationResult).where(ReplicationResult.user_id == user_id))
    db.execute(delete(Opportunity).where(Opportunity.poster_id == user_id))
    for c in db.execute(select(ReplicationChallenge).where(ReplicationChallenge.owner_id == user_id)).scalars().all():
        db.execute(delete(ReplicationResult).where(ReplicationResult.challenge_id == c.id))
        db.delete(c)
    db.flush()
