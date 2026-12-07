"""Functions other modules may call."""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import groups

from . import service
from .models import ClubPaper, ClubVote, JournalClub, PaperRoom
from .scheduler import schedule_due_sessions

__all__ = ["export_user_data", "room_for_paper", "schedule_due_sessions"]


def room_for_paper(db: Session, identifier: str, creator_id: str) -> dict[str, Any]:
    """Create or reuse the paper room for a DOI/arXiv identifier. Returns the room view plus `created`."""
    room, created = service.room_for_paper_obj(db, identifier, creator_id)
    return {**service.room_view(db, room, creator_id), "created": created}


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    gids = [g.id for g in groups.groups_of(db, user_id)]
    rooms = db.execute(select(PaperRoom).where(PaperRoom.group_id.in_(gids))).scalars().all() if gids else []
    proposed = db.execute(select(ClubPaper).where(ClubPaper.proposed_by == user_id)).scalars().all()
    votes = db.execute(select(ClubVote).where(ClubVote.user_id == user_id)).scalars().all()
    clubs_ = db.execute(select(JournalClub).where(JournalClub.group_id.in_(gids))).scalars().all() if gids else []
    return {
        "paper_rooms": [{"id": r.id, "title": r.title, "doi": r.doi, "arxiv_id": r.arxiv_id, "created_by_me": r.created_by == user_id}
                        for r in rooms],
        "club_memberships": [{"club_id": c.id, "name": c.name, "group_id": c.group_id} for c in clubs_],
        "papers_proposed": [{"id": p.id, "title": p.title, "key": p.key} for p in proposed],
        "votes": [{"paper_id": v.paper_id} for v in votes],
    }


