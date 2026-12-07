"""Functions other modules may call. None of them returns the full idea text except `full_text_for`, which
applies the same rule as the HTTP route (owner, or builder with a fully signed Idea Agreement)."""
from __future__ import annotations

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from . import service
from .models import Idea, IdeaMatch, IdeaReveal, IdeaScore
from .router import card, flag_on


def is_enabled() -> bool:
    """True when the matching/payment half is on (AGORA_FLAG_IDEAMARKET=1)."""
    return flag_on()


def teaser_card(db: Session, idea_id: str) -> dict | None:
    idea = db.get(Idea, idea_id)
    return card(db, idea) if idea is not None and idea.status != "withdrawn" else None


def scores(db: Session, idea_id: str) -> dict:
    return service.aggregate(db, idea_id)


def has_signed_agreement(db: Session, idea_id: str, builder_id: str) -> bool:
    return service.signed_match(db, idea_id, builder_id) is not None


def full_text_for(db: Session, idea_id: str, viewer_id: str) -> str | None:
    idea = db.get(Idea, idea_id)
    return service.read_full_text(db, idea, viewer_id) if idea is not None else None


def export_user_data(db: Session, user_id: str) -> dict:
    ideas = db.execute(select(Idea).where(Idea.owner_id == user_id)).scalars().all()
    matches = db.execute(select(IdeaMatch).where(or_(IdeaMatch.owner_id == user_id,
                                                     IdeaMatch.builder_id == user_id))).scalars().all()
    given = db.execute(select(IdeaScore).where(IdeaScore.expert_id == user_id)).scalars().all()
    return {"ideas": [{**card(db, i), "full_text": service.read_full_text(db, i, user_id)} for i in ideas],
            "matches": [{"id": m.id, "idea_id": m.idea_id, "status": m.status, "pitch": m.pitch if
                         m.builder_id == user_id else None, "deal_id": m.deal_id} for m in matches],
            "scores_given": [{"idea_id": s.idea_id, "novelty": s.novelty, "specificity": s.specificity,
                              "feasibility": s.feasibility, "note": s.note} for s in given]}


def delete_user_data(db: Session, user_id: str) -> None:
    """user.deleted: withdraw and blank the user's ideas, drop their scores and open matches. Signed matches
    are kept (the other party's contract record) without the pitch."""
    for idea in db.execute(select(Idea).where(Idea.owner_id == user_id)).scalars():
        idea.status, idea.teaser, idea.full_text_enc, idea.title = "withdrawn", "[deleted]", "", "[deleted]"
    for s in db.execute(select(IdeaScore).where(IdeaScore.expert_id == user_id)).scalars():
        db.delete(s)
    for m in db.execute(select(IdeaMatch).where(or_(IdeaMatch.owner_id == user_id,
                                                    IdeaMatch.builder_id == user_id))).scalars():
        m.pitch = ""
        if m.status != "signed":
            m.status = "declined"
    for r in db.execute(select(IdeaReveal).where(IdeaReveal.viewer_id == user_id)).scalars():
        r.viewer_id = "deleted"
    db.flush()
