from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agora.core.auth import Principal, require_human, require_member_human
from agora.core.db import get_db
from agora.core.errors import NotFound

from . import service
from .models import ConnectRequest, Interview

router = APIRouter(prefix="/requests", tags=["requests"])


class RequestIn(BaseModel):
    to_user_id: str
    note: str = Field(default="", max_length=600)
    proposed_time: datetime | None = None


class RateIn(BaseModel):
    good_fit: bool
    note: str = Field(default="", max_length=1000)


class GroupInterviewIn(BaseModel):
    group_id: str
    newcomer_id: str


class DeclineIn(BaseModel):
    note: str = Field(default="", max_length=300)
    share_note: bool = False


class DecideIn(BaseModel):
    admit: bool


def _req(r: ConnectRequest, viewer_id: str | None = None) -> dict:
    d = {"id": r.id, "from_user_id": r.from_user_id, "to_user_id": r.to_user_id, "note": r.note,
         "proposed_time": r.proposed_time, "status": r.status, "created_at": r.created_at}
    # the decliner always sees their own note; the requester only if it was shared
    visible = viewer_id == r.to_user_id or (viewer_id == r.from_user_id and r.decline_note_shared)
    if viewer_id is not None and r.status == "declined" and r.decline_note and visible:
        d["decline_note"] = r.decline_note
    return d


def _iv(iv: Interview) -> dict:
    return {"id": iv.id, "kind": iv.kind, "conversation_id": iv.conversation_id, "jitsi_url": iv.jitsi_url,
            "rate_due_at": iv.rate_due_at, "group_id": iv.group_id, "newcomer_id": iv.newcomer_id,
            "decision": iv.decision, "status": iv.status}


@router.post("", status_code=201)
def create(body: RequestIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    return _req(service.create_request(db, p.user_id, body.to_user_id, body.note, body.proposed_time))


@router.get("/incoming")
def incoming(folder: Literal["inbox", "filtered"] = "inbox", p: Principal = Depends(require_human),
             db: Session = Depends(get_db)) -> list[dict]:
    return [_req(r, p.user_id) | {"folder": r.folder} for r in service.list_requests(db, p.user_id, True, folder)]


@router.get("/outgoing")
def outgoing(p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> list[dict]:
    return [_req(r) for r in service.list_requests(db, p.user_id, False)]


@router.get("/connections")
def connections(detail: bool = False, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> list:
    # default stays a list of user ids (existing clients); ?detail=true gives {user_id, display_name, conversation_id}
    if detail:
        return service.connection_details(db, p.user_id)
    return service.connections_of(db, p.user_id)


@router.get("/interviews")
def interviews(p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> list[dict]:
    return service.my_interviews(db, p.user_id)


@router.delete("/connections/{user_id}", status_code=204)
def delete_connection(user_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> None:
    service.remove_connection(db, p.user_id, user_id)


@router.post("/connections/{user_id}/follow")
def follow(user_id: str, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    service.follow(db, p.user_id, user_id)
    return {"following": True}


@router.post("/interviews/{interview_id}/rate")
def rate(interview_id: str, body: RateIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    service.rate(db, interview_id, p.user_id, body.good_fit, body.note)
    return {"ok": True}  # never reveals the other side's rating


@router.post("/group-interviews", status_code=201)
def start_group(body: GroupInterviewIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    return _iv(service.start_group_interview(db, body.group_id, body.newcomer_id, p.user_id))


@router.get("/group-interviews/{interview_id}/ratings")
def group_ratings(interview_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return service.group_ratings_summary(db, interview_id, p.user_id)


@router.post("/group-interviews/{interview_id}/decide")
def decide(interview_id: str, body: DecideIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    return _iv(service.decide_group_interview(db, interview_id, p.user_id, body.admit))


@router.post("/{request_id}/accept")
def accept(request_id: str, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    req, iv = service.accept(db, request_id, p.user_id)
    # Commit here (not only in get_db) so the outbox opens the intro DM right after commit and the response can still
    # carry its conversation_id, as before. If the chat engine is down it is null; the worker retries and
    # GET /requests/interviews shows the link once the DM exists.
    db.commit()
    db.refresh(iv)
    db.refresh(req)
    return {"request": _req(req), "interview": _iv(iv)}


@router.post("/{request_id}/decline")
def decline(request_id: str, body: DeclineIn | None = None, p: Principal = Depends(require_human),
            db: Session = Depends(get_db)) -> dict:
    body = body or DeclineIn()
    return _req(service.decline(db, request_id, p.user_id, body.note, body.share_note), p.user_id)


@router.post("/{request_id}/withdraw")
def withdraw(request_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return _req(service.withdraw(db, request_id, p.user_id))


@router.get("/{request_id}")
def get_one(request_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    req = service.get_request(db, request_id)
    if p.user_id not in (req.from_user_id, req.to_user_id):
        raise NotFound("request not found")
    return _req(req, p.user_id)
