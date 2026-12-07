"""Journal clubs: creation, paper queue and voting."""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agora.core import groups
from agora.core.errors import BadRequest, Conflict, NotFound

from . import meeting
from .identifiers import parse_identifier
from .models import ClubPaper, ClubSession, ClubVote, JournalClub
from .resolver import resolve_metadata

CADENCES = {"weekly", "biweekly", "monthly"}
MAX_QUEUE = 50


def create_club(db: Session, user_id: str, group_id: str, name: str, cadence: str = "weekly", duration_min: int = 60,
                window_days: int = 3, wake_start: float = 8.0, wake_end: float = 21.0, start_after=None) -> JournalClub:
    groups.require_group_admin(db, group_id, user_id)
    if cadence not in CADENCES:
        raise BadRequest("cadence must be weekly, biweekly or monthly")
    if not 15 <= duration_min <= 240:
        raise BadRequest("duration_min must be between 15 and 240")
    if not 1 <= window_days <= 14:
        raise BadRequest("window_days must be between 1 and 14")
    if not (0 <= wake_start < wake_end <= 24) or (wake_end - wake_start) * 60 < duration_min:
        raise BadRequest("waking hours must fit the session duration")
    club = JournalClub(group_id=group_id, name=name.strip()[:200] or "Journal club", created_by=user_id, cadence=cadence,
                       duration_min=duration_min, window_days=window_days, wake_start=wake_start, wake_end=wake_end,
                       start_after=start_after, burden={})
    db.add(club)
    db.flush()
    return club


def get_club_for_member(db: Session, club_id: str, user_id: str) -> JournalClub:
    club = db.get(JournalClub, club_id)
    if club is None or not groups.is_member(db, club.group_id, user_id):
        raise NotFound("club not found")
    return club


def queue_paper(db: Session, club_id: str, user_id: str, identifier: str) -> ClubPaper:
    club = get_club_for_member(db, club_id, user_id)
    pid = parse_identifier(identifier)
    queued = db.execute(select(ClubPaper).where(ClubPaper.club_id == club.id, ClubPaper.status == "queued")).scalars().all()
    if any(p.key == pid.key for p in queued):
        raise Conflict("paper already queued")
    if len(queued) >= MAX_QUEUE:
        raise BadRequest("queue is full")
    meta = resolve_metadata(db, pid)
    paper = ClubPaper(club_id=club.id, group_id=club.group_id, key=pid.key, title=meta["title"], url=meta["url"],
                      proposed_by=user_id, meta={k: meta[k] for k in ("doi", "arxiv_id", "authors", "references", "year")})
    db.add(paper)
    db.flush()
    return paper


def vote(db: Session, paper_id: str, user_id: str) -> int:
    paper = db.get(ClubPaper, paper_id)
    if paper is None:
        raise NotFound("paper not found")
    get_club_for_member(db, paper.club_id, user_id)
    if paper.status != "queued":
        raise Conflict("voting is closed for this paper")
    if db.execute(select(ClubVote).where(ClubVote.paper_id == paper_id, ClubVote.user_id == user_id)).scalar_one_or_none() is None:
        db.add(ClubVote(paper_id=paper_id, user_id=user_id))
        db.flush()
    return vote_count(db, paper_id)


def unvote(db: Session, paper_id: str, user_id: str) -> int:
    paper = db.get(ClubPaper, paper_id)
    if paper is None:
        raise NotFound("paper not found")
    get_club_for_member(db, paper.club_id, user_id)
    row = db.execute(select(ClubVote).where(ClubVote.paper_id == paper_id, ClubVote.user_id == user_id)).scalar_one_or_none()
    if row:
        db.delete(row)
        db.flush()
    return vote_count(db, paper_id)


def vote_count(db: Session, paper_id: str) -> int:
    return db.execute(select(func.count()).select_from(ClubVote).where(ClubVote.paper_id == paper_id)).scalar_one()


def queue_view(db: Session, club_id: str) -> list[dict]:
    papers = db.execute(select(ClubPaper).where(ClubPaper.club_id == club_id, ClubPaper.status == "queued")).scalars().all()
    rows = [{"id": p.id, "title": p.title, "url": p.url, "key": p.key, "proposed_by": p.proposed_by,
             "votes": vote_count(db, p.id), "_c": p.created_at} for p in papers]
    rows.sort(key=lambda r: (-r["votes"], r["_c"]))
    for r in rows:
        r.pop("_c")
    return rows


def pick_paper(db: Session, club_id: str) -> ClubPaper | None:
    rows = queue_view(db, club_id)
    return db.get(ClubPaper, rows[0]["id"]) if rows else None


def club_view(db: Session, club: JournalClub) -> dict:
    sessions = db.execute(select(ClubSession).where(ClubSession.club_id == club.id).order_by(ClubSession.start_at.desc()).limit(10)
                          ).scalars().all()
    return {"id": club.id, "group_id": club.group_id, "name": club.name, "cadence": club.cadence,
            "duration_min": club.duration_min, "window_days": club.window_days, "wake_start": club.wake_start,
            "wake_end": club.wake_end, "active": club.active, "queue": queue_view(db, club.id),
            "sessions": [{"id": s.id, "start_at": s.start_at.isoformat(), "end_at": s.end_at.isoformat(),
                          "jitsi_url": meeting.link(s.id), "paper_id": s.paper_id, "status": s.status,
                          "fit": len(s.fit_user_ids or []), "missed": len(s.missed_user_ids or [])} for s in sessions]}
