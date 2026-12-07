from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_admin, require_human, require_member_human
from agora.core.db import get_db

from . import clubs, extras, meeting, scheduler, service

router = APIRouter(prefix="/paperrooms", tags=["paperrooms"])


class CreateRoom(BaseModel):
    identifier: str = Field(min_length=3, max_length=300)
    audience: str = "mine"


class TranslateIn(BaseModel):
    text: str = Field(min_length=1, max_length=extras.MAX_TEXT)
    target_language: str = Field(min_length=2, max_length=40)


class ClubIn(BaseModel):
    group_id: str
    name: str = Field(min_length=1, max_length=200)
    cadence: str = "weekly"
    duration_min: int = 60
    window_days: int = 3
    wake_start: float = 8.0
    wake_end: float = 21.0
    start_after: datetime | None = None


class PaperIn(BaseModel):
    identifier: str = Field(min_length=3, max_length=300)


def _too_many(exc: service.TooMany) -> HTTPException:
    return HTTPException(status_code=429, detail=str(exc))


@router.post("")
def create_room(body: CreateRoom, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)):
    try:
        room, created = service.room_for_paper_obj(db, body.identifier, p.user_id, body.audience)
    except service.TooMany as exc:
        raise _too_many(exc) from exc
    return {**service.room_view(db, room, p.user_id), "created": created}


@router.get("")
def my_rooms(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return {"rooms": service.list_rooms(db, p.user_id)}


@router.post("/translate")
def translate(body: TranslateIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return extras.translate(body.text, body.target_language, db, p.user_id)


@router.post("/clubs")
def create_club(body: ClubIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)):
    club = clubs.create_club(db, p.user_id, **body.model_dump())
    return clubs.club_view(db, club)


@router.get("/clubs/{club_id}")
def get_club(club_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return clubs.club_view(db, clubs.get_club_for_member(db, club_id, p.user_id))


@router.post("/clubs/{club_id}/papers")
def queue_paper(club_id: str, body: PaperIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    paper = clubs.queue_paper(db, club_id, p.user_id, body.identifier)
    return {"id": paper.id, "title": paper.title, "url": paper.url}


@router.post("/clubs/papers/{paper_id}/vote")
def vote(paper_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return {"votes": clubs.vote(db, paper_id, p.user_id)}


@router.delete("/clubs/papers/{paper_id}/vote")
def unvote(paper_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return {"votes": clubs.unvote(db, paper_id, p.user_id)}


@router.post("/clubs/{club_id}/schedule")
def schedule_now(club_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    club = clubs.get_club_for_member(db, club_id, p.user_id)
    from agora.core import groups

    groups.require_group_admin(db, club.group_id, p.user_id)
    sess = scheduler.schedule_next(db, club, datetime.now(UTC))
    return {"session_id": sess.id if sess else None, "start_at": sess.start_at.isoformat() if sess else None,
            "jitsi_url": meeting.link(sess.id) if sess else None}


@router.post("/clubs/run-due")
def run_due(p: Principal = Depends(require_admin), db: Session = Depends(get_db)):
    return scheduler.schedule_due_sessions(db, datetime.now(UTC))


@router.get("/maps/{group_id}")
def literature_map(group_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return extras.literature_map(db, group_id, p.user_id)


@router.get("/{room_id}")
def get_room(room_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return service.room_view(db, service.get_room_for_member(db, room_id, p.user_id), p.user_id)


@router.post("/{room_id}/join")
def join(room_id: str, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)):
    return service.room_view(db, service.join_room(db, room_id, p.user_id), p.user_id)


@router.post("/{room_id}/leave")
def leave(room_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    service.leave_room(db, room_id, p.user_id)
    return {"left": True}


@router.post("/{room_id}/regenerate")
def regenerate(room_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    try:
        room = service.regenerate(db, room_id, p.user_id)
    except service.TooMany as exc:
        raise _too_many(exc) from exc
    return {"summary": room.summary, "questions": room.questions, "summary_is_ai": True}
