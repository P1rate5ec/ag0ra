"""Answering surveys: who may see and answer one, anti-bot checks, withdrawal and reports."""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agora.core import groups as cg
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.ids import utcnow
from agora.core.models import User
from agora.core.notify import notify

from . import service as svc
from .models import Survey, SurveyReport, SurveyResponse, SurveyStart

MIN_ACCOUNT_AGE_DAYS = 7
MIN_SECONDS_PER_QUESTION = 2
MAX_ANSWERS_PER_DAY = 20
REPORTS_TO_PAUSE = 3


def _aware(dt):
    from datetime import UTC
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=UTC)


def _count(db: Session, survey_id: str) -> int:
    return db.execute(select(func.count()).select_from(SurveyResponse).where(
        SurveyResponse.survey_id == survey_id)).scalar_one()


def eligible(db: Session, s: Survey, user_id: str) -> bool:
    """True if this person may see and answer `s` now. Never tells the owner anything."""
    if s.status != "live" or s.owner_id == user_id:
        return False
    if s.closes_at and _aware(s.closes_at) <= utcnow():
        return False
    user = db.get(User, user_id)
    if user is None or user.is_agent or user.status != "active" or not (user.age_checked or user.adult_confirmed):
        return False
    if s.audience == "group":
        return cg.is_member(db, s.group_id, user_id)
    created = _aware(user.created_at)
    if created and utcnow() - created < timedelta(days=MIN_ACCOUNT_AGE_DAYS):
        return False
    pref = svc.prefs_row(db, user_id)
    if not (pref and pref.opted_in) or (s.sponsored and not pref.show_sponsored):
        return False
    if _count(db, s.id) >= s.max_responses:
        return False
    try:
        from agora.modules.moderation import api as mod
        if mod.is_blocked(db, s.owner_id, user_id):
            return False
    except ImportError:
        pass
    return svc.matches(db, s, user_id)


def answered(db: Session, s: Survey, tag: str) -> bool:
    return db.execute(select(SurveyResponse.id).where(
        SurveyResponse.survey_id == s.id, SurveyResponse.respondent_tag == tag)).first() is not None


def byline(db: Session, s: Survey) -> str:
    try:
        from agora.modules.profile import api as p
        persona = p.persona_for(db, s.owner_id)
        if persona and persona.get("pen_name"):
            return persona["pen_name"]
    except Exception:  # noqa: BLE001, S110
        pass
    return "An Agora research team"


def public_view(db: Session, s: Survey) -> dict[str, Any]:
    """What a respondent sees: never the owner's real identity, targeting reach or response counts."""
    qs = [{k: v for k, v in q.items() if k != "expected"} for q in s.questions]
    return {"id": s.id, "audience": s.audience, "title": s.title, "description": s.description,
            "by": s.sponsor_name if s.sponsored else byline(db, s),
            "sponsored": s.sponsored, "label": "Sponsored" if s.sponsored else None,
            "likes": s.likes, "dislikes": s.dislikes,
            "questions": qs, "consent_text": s.consent_text, "ethics": s.ethics, "raw_export": s.raw_export,
            "retention_days": s.retention_days, "min_k": s.min_k,
            "closes_at": s.closes_at.isoformat() if s.closes_at else None,
            "privacy": ("Answers are stored without your name or account. The team sees only totals once at least "
                        f"{s.min_k} people answer" + (", and may download anonymous rows" if s.raw_export else "")
                        + ". You can withdraw your answers until the survey closes.")}


def available(db: Session, user_id: str) -> list[dict]:
    group_ids = [g.id for g in cg.groups_of(db, user_id)]
    stmt = select(Survey).where(Survey.status == "live").order_by(Survey.closes_at).limit(500)
    out = []
    for s in db.execute(stmt).scalars():
        if s.audience == "group" and s.group_id not in group_ids:
            continue
        if eligible(db, s, user_id) and not answered(db, s, svc.tag_for(s, user_id)):
            out.append({"id": s.id, "title": s.title, "audience": s.audience, "group_id": s.group_id,
                        "by": s.sponsor_name if s.sponsored else byline(db, s), "questions": len(s.questions),
                        "sponsored": s.sponsored, "label": "Sponsored" if s.sponsored else None,
                        "likes": s.likes, "dislikes": s.dislikes,
                        "closes_at": s.closes_at.isoformat() if s.closes_at else None})
        if len(out) >= 50:
            break
    return out


def open_for(db: Session, survey_id: str, user_id: str) -> dict:
    s = svc.get_survey(db, survey_id)
    if not eligible(db, s, user_id):
        raise NotFound("survey not found")
    tag = svc.tag_for(s, user_id)
    if answered(db, s, tag):
        raise Conflict("you already answered this survey")
    start = db.execute(select(SurveyStart).where(SurveyStart.survey_id == s.id,
                                                 SurveyStart.respondent_tag == tag)).scalar_one_or_none()
    if start is None:
        db.add(SurveyStart(survey_id=s.id, respondent_tag=tag, started_at=utcnow()))
        db.flush()
    return public_view(db, s)


def _check_answer(q: dict, a: Any) -> Any:
    t = q["type"]
    if t in ("single", "attention"):
        if a not in q["options"]:
            raise BadRequest(f"{q['id']}: pick one of the options")
        return a
    if t == "multi":
        if not isinstance(a, list) or not a or any(x not in q["options"] for x in a):
            raise BadRequest(f"{q['id']}: pick from the options")
        return sorted(set(a), key=q["options"].index)
    if t == "scale":
        if not isinstance(a, int) or isinstance(a, bool) or not q["min"] <= a <= q["max"]:
            raise BadRequest(f"{q['id']}: choose {q['min']} to {q['max']}")
        return a
    if t == "number":
        if not isinstance(a, int | float) or isinstance(a, bool):
            raise BadRequest(f"{q['id']}: a number is required")
        if (q.get("min") is not None and a < q["min"]) or (q.get("max") is not None and a > q["max"]):
            raise BadRequest(f"{q['id']}: out of range")
        return a
    text = str(a).strip()[:2000]
    svc._check_text(text)
    return text


def submit(db: Session, survey_id: str, user_id: str, consent: bool, answers: dict) -> dict:
    s = svc.get_survey(db, survey_id)
    if not eligible(db, s, user_id):
        raise NotFound("survey not found")
    if s.audience == "agora" and not consent:
        raise BadRequest("please read and accept the consent text first")
    tag = svc.tag_for(s, user_id)
    if answered(db, s, tag):
        raise Conflict("you already answered this survey")
    start = db.execute(select(SurveyStart).where(SurveyStart.survey_id == s.id,
                                                 SurveyStart.respondent_tag == tag)).scalar_one_or_none()
    if start is None:
        raise BadRequest("open the survey before submitting")
    if (utcnow() - _aware(start.started_at)).total_seconds() < MIN_SECONDS_PER_QUESTION * len(s.questions):
        raise BadRequest("that was too fast; please take a moment to read each question")
    try:
        from agora.modules.moderation import api as mod
        if not mod.allow_action(db, user_id, "surveys.answer", MAX_ANSWERS_PER_DAY, 86400):
            raise Conflict("daily survey limit reached; try again tomorrow")
    except ImportError:
        pass
    clean, excluded = {}, False
    for q in s.questions:
        if q["id"] not in answers or answers[q["id"]] in (None, "", []):
            if q["required"]:
                raise BadRequest(f"{q['id']} is required")
            continue
        clean[q["id"]] = _check_answer(q, answers[q["id"]])
        if q["type"] == "attention" and clean[q["id"]] != q["expected"]:
            excluded = True
    s.response_seq += 1
    db.add(SurveyResponse(survey_id=s.id, respondent_tag=tag, seq=s.response_seq, answers=clean, excluded=excluded))
    db.delete(start)
    db.flush()
    return {"status": "recorded", "can_withdraw_until": s.closes_at.isoformat() if s.closes_at else None}


def withdraw(db: Session, survey_id: str, user_id: str) -> dict:
    s = svc.get_survey(db, survey_id)
    if s.status not in ("live", "paused"):
        raise Conflict("this survey has closed; answers can no longer be withdrawn")
    tag = svc.tag_for(s, user_id)
    row = db.execute(select(SurveyResponse).where(SurveyResponse.survey_id == s.id,
                                                  SurveyResponse.respondent_tag == tag)).scalar_one_or_none()
    if row is None:
        raise NotFound("no answers to withdraw")
    db.delete(row)
    db.flush()
    return {"status": "withdrawn"}


def report(db: Session, survey_id: str, user_id: str, reason: str) -> dict:
    s = svc.get_survey(db, survey_id)
    if not (eligible(db, s, user_id) or answered(db, s, svc.tag_for(s, user_id))):
        raise NotFound("survey not found")
    tag = svc.tag_for(s, user_id)
    if db.execute(select(SurveyReport.id).where(SurveyReport.survey_id == s.id,
                                                SurveyReport.reporter_tag == tag)).first():
        return {"status": "already_reported"}
    db.add(SurveyReport(survey_id=s.id, reporter_tag=tag, reason=reason[:200]))
    s.reports += 1
    try:
        from agora.modules.moderation import api as mod
        mod.report(db, user_id, "other", f"survey:{s.id}", reason[:200] or "survey")
    except ImportError:
        pass
    if s.reports >= REPORTS_TO_PAUSE and s.status == "live":
        s.status = "paused"
        notify(db, s.owner_id, "surveys.paused", "Your survey is paused for review", s.title, {"survey_id": s.id})
    db.flush()
    return {"status": "reported"}


def moderate(db: Session, survey_id: str, action: str) -> dict:
    s = svc.get_survey(db, survey_id)
    if action == "restore" and s.status == "paused":
        s.status = "live"
    elif action == "remove":
        s.status = "removed"
    else:
        raise Forbidden("action must be restore (paused surveys) or remove")
    db.flush()
    return {"survey_id": s.id, "status": s.status}
