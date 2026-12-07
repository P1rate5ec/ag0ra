"""Functions other modules may call, plus periodic jobs. See README.md."""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.ids import utcnow

from . import service as svc
from .models import Survey, SurveyComment, SurveyReaction, SurveyReport, SurveyResponse, SurveyStart


def _aware(dt):
    from datetime import UTC
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=UTC)


def is_opted_in(db: Session, user_id: str) -> bool:
    """Whether the member agreed to be shown Agora-wide surveys."""
    return svc.get_prefs(db, user_id)["opted_in"]


def close_due(db: Session, now=None) -> int:
    """Close live surveys whose time is up. Returns the count."""
    now = now or utcnow()
    n = 0
    for s in db.execute(select(Survey).where(Survey.status.in_(("live", "paused")))).scalars():
        if s.closes_at and _aware(s.closes_at) <= now:
            s.status = "closed"
            n += 1
    db.flush()
    return n


def purge_expired(db: Session, now=None) -> int:
    """Erase surveys (and all answers) whose retention period after closing has passed."""
    now = now or utcnow()
    n = 0
    for s in db.execute(select(Survey).where(Survey.status.in_(("closed", "removed")))).scalars().all():
        if s.closes_at and _aware(s.closes_at) + timedelta(days=s.retention_days) <= now:
            svc.erase(db, s)
            n += 1
    return n


PERIODIC_JOBS = [("surveys.close_due", close_due, 600), ("surveys.purge_expired", purge_expired, 86400)]


def _answered_surveys(db: Session, user_id: str) -> list[tuple[Survey, SurveyResponse]]:
    # Responses carry no user id; recompute this person's keyed tag per survey. O(surveys): fine at prototype scale.
    out = []
    for s in db.execute(select(Survey)).scalars():
        r = db.execute(select(SurveyResponse).where(SurveyResponse.survey_id == s.id,
                                                    SurveyResponse.respondent_tag == svc.tag_for(s, user_id))
                       ).scalar_one_or_none()
        if r is not None:
            out.append((s, r))
    return out


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    owned = db.execute(select(Survey).where(Survey.owner_id == user_id)).scalars().all()
    return {
        "prefs": svc.get_prefs(db, user_id),
        "surveys_created": [{"id": s.id, "title": s.title, "status": s.status, "audience": s.audience,
                             "questions": s.questions, "paid": s.paid, "price_minor": s.price_minor} for s in owned],
        "my_comments": [{"survey_id": c.survey_id, "text": c.text, "status": c.status}
                        for c in db.execute(select(SurveyComment).where(SurveyComment.author_id == user_id)).scalars()],
        "my_answers": [{"survey_id": s.id, "title": s.title, "answers": r.answers} for s, r in _answered_surveys(db, user_id)],
    }


def delete_user_data(db: Session, user_id: str) -> None:
    """Account deletion: erase the person's surveys (with their answers), their answers elsewhere, starts, reports, prefs."""
    for s, r in _answered_surveys(db, user_id):
        db.delete(r)
    for s in db.execute(select(Survey)).scalars().all():
        tag = svc.tag_for(s, user_id)
        for model, col in ((SurveyStart, SurveyStart.respondent_tag), (SurveyReport, SurveyReport.reporter_tag),
                           (SurveyReaction, SurveyReaction.reactor_tag)):
            for row in db.execute(select(model).where(model.survey_id == s.id, col == tag)).scalars():
                if model is SurveyReaction:
                    s.likes -= row.value == 1
                    s.dislikes -= row.value == -1
                db.delete(row)
    for c in db.execute(select(SurveyComment).where(SurveyComment.author_id == user_id)).scalars().all():
        db.delete(c)
    for s in db.execute(select(Survey).where(Survey.owner_id == user_id)).scalars().all():
        svc.erase(db, s)
    pref = svc.prefs_row(db, user_id)
    if pref is not None:
        db.delete(pref)
    db.flush()
