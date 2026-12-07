"""Likes, dislikes and comments on polls and surveys.

Who can see and react: the owner, anyone the survey is shown to, and anyone who answered it. Counts are public;
who liked what is not stored against a user id (keyed tag). Comments show the author's pen name, never the real name.
Only the author or a moderator can remove a comment (owners cannot silence critics on their own survey).
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.errors import BadRequest, Forbidden, NotFound

from . import service as svc
from . import taking
from .models import Survey, SurveyComment, SurveyReaction

VALUES = {"like": 1, "dislike": -1, "none": 0}


def can_view(db: Session, s: Survey, user_id: str) -> bool:
    if s.owner_id == user_id:
        return True
    if s.status not in ("live", "paused", "closed"):
        return False
    return taking.eligible(db, s, user_id) or taking.answered(db, s, svc.tag_for(s, user_id))


def _visible(db: Session, survey_id: str, user_id: str) -> Survey:
    s = svc.get_survey(db, survey_id)
    if not can_view(db, s, user_id):
        raise NotFound("survey not found")
    return s


def react(db: Session, survey_id: str, user_id: str, value: str) -> dict:
    if value not in VALUES:
        raise BadRequest("value must be like, dislike or none")
    s = _visible(db, survey_id, user_id)
    tag = svc.tag_for(s, user_id)
    row = db.execute(select(SurveyReaction).where(SurveyReaction.survey_id == s.id,
                                                  SurveyReaction.reactor_tag == tag)).scalar_one_or_none()
    old = row.value if row else 0
    new = VALUES[value]
    if old == 1:
        s.likes -= 1
    elif old == -1:
        s.dislikes -= 1
    if new == 1:
        s.likes += 1
    elif new == -1:
        s.dislikes += 1
    if row and new == 0:
        db.delete(row)
    elif row:
        row.value = new
    elif new:
        db.add(SurveyReaction(survey_id=s.id, reactor_tag=tag, value=new))
    db.flush()
    return {"survey_id": s.id, "likes": s.likes, "dislikes": s.dislikes, "mine": value}


def _author(db: Session, user_id: str) -> str:
    try:
        from agora.modules.profile import api as p
        persona = p.persona_for(db, user_id)
        if persona and persona.get("pen_name"):
            return persona["pen_name"]
    except Exception:  # noqa: BLE001, S110
        pass
    return "Agora member"


def _view(db: Session, c: SurveyComment, viewer_id: str) -> dict:
    return {"id": c.id, "author": _author(db, c.author_id), "mine": c.author_id == viewer_id,
            "text": c.text, "created_at": c.created_at.isoformat() if c.created_at else None}


def comments(db: Session, survey_id: str, user_id: str) -> list[dict]:
    s = _visible(db, survey_id, user_id)
    try:
        from agora.modules.moderation import api as mod
        blocked = mod.blocked_ids(db, user_id)
    except ImportError:
        blocked = set()
    rows = db.execute(select(SurveyComment).where(SurveyComment.survey_id == s.id, SurveyComment.status == "visible")
                      .order_by(SurveyComment.created_at).limit(500)).scalars()
    return [_view(db, c, user_id) for c in rows if c.author_id not in blocked]


def add_comment(db: Session, survey_id: str, user_id: str, text: str) -> dict:
    s = _visible(db, survey_id, user_id)
    text = text.strip()
    if not 1 <= len(text) <= 2000:
        raise BadRequest("comments are 1 to 2000 characters")
    svc._check_text(text)
    try:
        from agora.modules.moderation import api as mod
        if not mod.allow_action(db, user_id, "surveys.comment", 30, 3600):
            raise BadRequest("slow down: too many comments this hour")
    except ImportError:
        pass
    c = SurveyComment(survey_id=s.id, author_id=user_id, text=text)
    db.add(c)
    db.flush()
    return _view(db, c, user_id)


def remove_comment(db: Session, comment_id: str, user_id: str, is_moderator: bool) -> dict:
    c = db.get(SurveyComment, comment_id)
    if c is None or c.status != "visible":
        raise NotFound("comment not found")
    if c.author_id == user_id:
        c.status = "deleted"
    elif is_moderator:
        c.status = "removed"
    else:
        raise Forbidden("only the author or a moderator can remove a comment")
    db.flush()
    return {"id": c.id, "status": c.status}


def report_comment(db: Session, comment_id: str, user_id: str, reason: str) -> dict:
    c = db.get(SurveyComment, comment_id)
    if c is None or c.status != "visible":
        raise NotFound("comment not found")
    _visible(db, c.survey_id, user_id)
    try:
        from agora.modules.moderation import api as mod
        mod.report(db, user_id, "other", f"survey_comment:{c.id}", reason[:200] or "comment")
    except ImportError:
        pass
    return {"status": "reported"}
