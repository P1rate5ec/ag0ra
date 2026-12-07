from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human, require_member_human
from agora.core.db import get_db

from . import opportunity as opp
from . import replicate as rep
from . import service as svc

router = APIRouter(prefix="/missingpiece", tags=["missingpiece"])


class CreateIn(BaseModel):
    title: str = Field(max_length=300)
    description: str = Field(default="", max_length=5000)
    skills: list[str] = Field(default_factory=list, max_length=20)
    field: str = Field(default="", max_length=200)
    offers: list[str] = Field(default_factory=list)
    visibility: str = "targeted"
    group_id: str | None = None


class RespondIn(BaseModel):
    response: str  # help | decline
    note: str = Field(default="", max_length=2000)


class ReferIn(BaseModel):
    user_id: str


class CloseIn(BaseModel):
    helper_id: str | None = None
    note: str = Field(default="", max_length=2000)


class InviteIn(BaseModel):
    group_id: str


class SettingsIn(BaseModel):
    pings_enabled: bool


@router.post("/requests", status_code=201)
def create(body: CreateIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    req = svc.create_request(db, p.user_id, **body.model_dump())
    return svc.view(req, True)


@router.get("/requests/mine")
def mine(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    return svc.list_mine(db, p.user_id)


@router.get("/board")
def board(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    return svc.board(db, p.user_id)


@router.get("/inbox")
def inbox(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    return svc.inbox(db, p.user_id)


@router.get("/settings")
def get_settings(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    return {"pings_enabled": svc.pings_enabled(db, p.user_id)}


@router.put("/settings")
def put_settings(body: SettingsIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return svc.set_pings_enabled(db, p.user_id, body.pings_enabled)


@router.get("/requests/{request_id}")
def detail(request_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    return svc.get_visible(db, request_id, p.user_id)


@router.post("/requests/{request_id}/respond")
def respond(request_id: str, body: RespondIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    ping = svc.respond(db, request_id, p.user_id, body.response, body.note)
    return {"status": ping.status}


@router.post("/requests/{request_id}/refer", status_code=201)
def refer(request_id: str, body: ReferIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    svc.refer(db, request_id, p.user_id, body.user_id)
    return {"referred": body.user_id}


@router.get("/requests/{request_id}/helpers")
def helpers(request_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    return svc.helpers(db, request_id, p.user_id)


@router.get("/requests/{request_id}/helpers/{helper_id}/connect")
def connect(request_id: str, helper_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return svc.connect_data(db, request_id, p.user_id, helper_id)


@router.post("/requests/{request_id}/helpers/{helper_id}/invite")
def invite(request_id: str, helper_id: str, body: InviteIn, p: Principal = Depends(require_member_human),
           db: Session = Depends(get_db)) -> dict:
    return svc.invite_to_group(db, request_id, p.user_id, helper_id, body.group_id)


@router.post("/requests/{request_id}/close")
def close(request_id: str, body: CloseIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return svc.view(svc.close_request(db, request_id, p.user_id, body.helper_id, body.note), True)


# ---- opportunities -------------------------------------------------------------------------

class OppIn(BaseModel):
    kind: str
    title: str = Field(max_length=300)
    description: str = Field(default="", max_length=5000)
    fields: list[str] = Field(default_factory=list, max_length=20)
    deadline: date | None = None
    url: str = Field(default="", max_length=1000)


class TeamIn(BaseModel):
    user_ids: list[str]
    name: str = Field(default="", max_length=200)


class AnswerIn(BaseModel):
    accept: bool


@router.post("/opportunities", status_code=201)
def opp_create(body: OppIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return opp.view(opp.create(db, p.user_id, **body.model_dump()))


@router.get("/opportunities")
def opp_list(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    return opp.for_user(db, p.user_id)


@router.get("/team-invites")
def opp_invites(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    return opp.my_invites(db, p.user_id)


@router.post("/team-invites/{invite_id}/answer")
def opp_answer(invite_id: str, body: AnswerIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    return opp.answer_invite(db, invite_id, p.user_id, body.accept)


@router.get("/opportunities/{opp_id}/matches")
def opp_matches(opp_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    return opp.matches(db, opp_id, p.user_id)


@router.post("/opportunities/{opp_id}/team", status_code=201)
def opp_team(opp_id: str, body: TeamIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    return opp.form_team(db, opp_id, p.user_id, body.user_ids, body.name)


# ---- replication ---------------------------------------------------------------------------

class ChallengeIn(BaseModel):
    subject_kind: str
    subject_id: str = Field(max_length=128)
    title: str = Field(max_length=300)
    description: str = Field(default="", max_length=5000)
    code_url: str = Field(default="", max_length=1000)
    data_url: str = Field(default="", max_length=1000)
    required_agreeing: int = 2


class ResultIn(BaseModel):
    outcome: str
    report: str = Field(default="", max_length=10000)
    artifact_hashes: list[str] = Field(default_factory=list, max_length=50)


class OwnerResponseIn(BaseModel):
    response: str = Field(max_length=5000)


@router.post("/replications", status_code=201)
def rep_open(body: ChallengeIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return rep.view(rep.open_challenge(db, p.user_id, **body.model_dump()))


@router.get("/replications")
def rep_list(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    return rep.list_open(db, p.user_id)


@router.get("/replications/{cid}")
def rep_get(cid: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    c = rep.get(db, cid)
    if svc.is_blocked(db, c.owner_id, p.user_id):
        from agora.core.errors import NotFound
        raise NotFound("challenge not found")
    return {**rep.view(c), "results": rep.results(db, cid)}


@router.post("/replications/{cid}/results", status_code=201)
def rep_submit(cid: str, body: ResultIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    r = rep.submit_result(db, cid, p.user_id, body.outcome, body.report, body.artifact_hashes)
    return {"id": r.id, "badges": rep.subject_badges(db, rep.get(db, cid).subject_kind, rep.get(db, cid).subject_id)}


@router.post("/replications/results/{rid}/respond")
def rep_respond(rid: str, body: OwnerResponseIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    rep.respond_to_result(db, rid, p.user_id, body.response)
    return {"ok": True}


@router.post("/replications/{cid}/close")
def rep_close(cid: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return rep.view(rep.close_challenge(db, cid, p.user_id))
