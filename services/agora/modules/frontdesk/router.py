from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human, require_moderator
from agora.core.db import get_db
from agora.modules.staffaudit import api as staffaudit

from . import asking, queue
from . import service as svc
from .models import Desk, DeskNote

router = APIRouter(prefix="/frontdesk", tags=["frontdesk"])


def optional_principal(request: Request, authorization: str | None = Header(default=None),
                       db: Session = Depends(get_db)) -> Principal | None:
    if not authorization:
        return None
    p = get_principal(authorization, db, request)  # with the request: the age gate and rate limit apply
    if p.is_agent:
        raise HTTPException(status_code=403, detail="AI agents cannot ask the front desk")
    return p


class CreateIn(BaseModel):
    identifier: str = Field(max_length=400)


class SettingsIn(BaseModel):
    away: bool | None = None
    away_message: str | None = Field(default=None, max_length=500)
    digest: str | None = None


class StaffIn(BaseModel):
    user_id: str


class NoteIn(BaseModel):
    title: str = Field(max_length=200)
    body: str = Field(max_length=8000)
    kind: str = "other"
    quotable: bool = False


class NotePatch(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    body: str | None = Field(default=None, max_length=8000)
    kind: str | None = None
    quotable: bool | None = None


class AskIn(BaseModel):
    text: str = Field(max_length=2000)


class AnswerIn(BaseModel):
    text: str = Field(max_length=4000)
    save_as_note: bool = False
    note_title: str = Field(default="", max_length=200)
    quotable: bool = False
    publish: bool = False


class PublishIn(BaseModel):
    published: bool = True


class ReportIn(BaseModel):
    reason: str = Field(max_length=100)
    details: str = Field(default="", max_length=2000)
    question_id: str | None = None


class ModIn(BaseModel):
    reason: str = Field(default="", max_length=500)


def _ip(request: Request) -> str:
    return request.client.host if request.client else ""


# ------------------------------------------------------------------ desks (authors and staff)
@router.post("/desks", status_code=201)
def create_desk(body: CreateIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return svc.desk_view(db, svc.create_desk(db, p.user_id, body.identifier))


@router.get("/desks/mine")
def my_desks(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    from .models import DeskStaff
    ids = set(db.execute(select(DeskStaff.desk_id).where(DeskStaff.user_id == p.user_id)).scalars())
    rows = db.execute(select(Desk).where((Desk.owner_id == p.user_id) | (Desk.id.in_(ids)))).scalars()
    return [{**svc.desk_view(db, d), "waiting": queue.count_waiting(db, d)} for d in rows]


@router.get("/desks/{desk_id}")
def get_desk(desk_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    return svc.desk_view(db, svc.manage(db, desk_id, p.user_id))


@router.patch("/desks/{desk_id}")
def patch_desk(desk_id: str, body: SettingsIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    d = svc.manage(db, desk_id, p.user_id, owner_only=True)
    return svc.desk_view(db, svc.update_settings(db, d, body.away, body.away_message, body.digest))


@router.post("/desks/{desk_id}/staff", status_code=201)
def add_staff(desk_id: str, body: StaffIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    d = svc.manage(db, desk_id, p.user_id, owner_only=True)
    svc.add_staff(db, d, body.user_id)
    return svc.desk_view(db, d)


@router.delete("/desks/{desk_id}/staff/{user_id}")
def remove_staff(desk_id: str, user_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    d = svc.manage(db, desk_id, p.user_id, owner_only=True)
    svc.remove_staff(db, d, user_id)
    return svc.desk_view(db, d)


@router.get("/desks/{desk_id}/notes")
def list_notes(desk_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    d = svc.manage(db, desk_id, p.user_id)
    rows = db.execute(select(DeskNote).where(DeskNote.desk_id == d.id).order_by(DeskNote.created_at)).scalars()
    return [svc.note_view(n) for n in rows]


@router.post("/desks/{desk_id}/notes", status_code=201)
def add_note(desk_id: str, body: NoteIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    d = svc.manage(db, desk_id, p.user_id)
    return svc.note_view(svc.add_note(db, d, p.user_id, body.title, body.body, body.kind, body.quotable))


@router.patch("/desks/{desk_id}/notes/{note_id}")
def edit_note(desk_id: str, note_id: str, body: NotePatch, p: Principal = Depends(require_human),
              db: Session = Depends(get_db)) -> dict:
    d = svc.manage(db, desk_id, p.user_id)
    return svc.note_view(svc.edit_note(db, d, note_id, **body.model_dump()))


@router.delete("/desks/{desk_id}/notes/{note_id}")
def delete_note(desk_id: str, note_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    svc.delete_note(db, svc.manage(db, desk_id, p.user_id), note_id)
    return {"deleted": True}


@router.get("/desks/{desk_id}/questions")
def questions(desk_id: str, status: str | None = None, p: Principal = Depends(get_principal),
              db: Session = Depends(get_db)) -> list[dict]:
    return queue.list_questions(db, svc.manage(db, desk_id, p.user_id), status)


@router.post("/desks/{desk_id}/questions/{qid}/answer")
def answer(desk_id: str, qid: str, body: AnswerIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    d = svc.manage(db, desk_id, p.user_id)
    return queue.author_answer(db, d, queue.get_question(db, d, qid), p.user_id, body.text, body.save_as_note,
                               body.note_title, body.quotable, body.publish)


@router.post("/desks/{desk_id}/questions/{qid}/save-note", status_code=201)
def save_note(desk_id: str, qid: str, quotable: bool = False, p: Principal = Depends(require_human),
              db: Session = Depends(get_db)) -> dict:
    d = svc.manage(db, desk_id, p.user_id)
    return svc.note_view(queue.save_note(db, d, queue.get_question(db, d, qid), p.user_id, "", quotable))


@router.post("/desks/{desk_id}/questions/{qid}/publish")
def publish(desk_id: str, qid: str, body: PublishIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    d = svc.manage(db, desk_id, p.user_id)
    q = queue.get_question(db, d, qid)
    queue.set_published(db, q, body.published)
    return queue.staff_question_view(q)


@router.post("/desks/{desk_id}/questions/{qid}/dismiss")
def dismiss(desk_id: str, qid: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    d = svc.manage(db, desk_id, p.user_id)
    q = queue.get_question(db, d, qid)
    queue.dismiss(db, q)
    return queue.staff_question_view(q)


@router.post("/desks/{desk_id}/digest/send")
def send_digest(desk_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return {"sent": queue.flush_digest(db, svc.manage(db, desk_id, p.user_id))}


@router.get("/desks/{desk_id}/stats")
def desk_stats(desk_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    return queue.stats(db, svc.manage(db, desk_id, p.user_id))


@router.post("/desks/{desk_id}/ask")
def ask_signed_in(desk_id: str, body: AskIn, request: Request, p: Principal = Depends(require_human),
                  db: Session = Depends(get_db)) -> dict:
    return asking.ask(db, svc.get_desk(db, desk_id), body.text, p.user_id, _ip(request))


# ------------------------------------------------------------------ moderators
def _desk_by_id(db: Session, desk_id: str) -> Desk:
    return svc.get_desk(db, desk_id)


@router.post("/desks/{desk_id}/verify")
def verify(desk_id: str, p: Principal = Depends(require_moderator), db: Session = Depends(get_db)) -> dict:
    return staffaudit.audited(db, p, "frontdesk.verify", svc.desk_view(db, queue.moderate_desk(db, _desk_by_id(db, desk_id),
                              "verify")), ("desk", desk_id))


@router.post("/desks/{desk_id}/takedown")
def takedown(desk_id: str, body: ModIn, p: Principal = Depends(require_moderator), db: Session = Depends(get_db)) -> dict:
    return staffaudit.audited(db, p, "frontdesk.takedown", svc.desk_view(db, queue.moderate_desk(
        db, _desk_by_id(db, desk_id), "takedown", body.reason)), ("desk", desk_id), body.reason)


@router.post("/desks/{desk_id}/restore")
def restore(desk_id: str, p: Principal = Depends(require_moderator), db: Session = Depends(get_db)) -> dict:
    return staffaudit.audited(db, p, "frontdesk.restore", svc.desk_view(db, queue.moderate_desk(db, _desk_by_id(db, desk_id),
                              "restore")), ("desk", desk_id))


@router.post("/desks/{desk_id}/questions/{qid}/hide")
def hide(desk_id: str, qid: str, p: Principal = Depends(require_moderator), db: Session = Depends(get_db)) -> dict:
    d = _desk_by_id(db, desk_id)
    queue.hide_question(db, queue.get_question(db, d, qid))
    staffaudit.record(db, p, "frontdesk.hide_question", [], ("desk_question", qid))
    return {"hidden": True}


# ------------------------------------------------------------------ public page (no auth)
def _public_desk(db: Session, slug: str) -> Desk:
    d = db.execute(select(Desk).where(Desk.slug == slug, Desk.status == "active")).scalar_one_or_none()
    if d is None:
        raise HTTPException(status_code=404, detail="desk not found", headers={"Cache-Control": "no-store"})
    return d


@router.get("/public/{slug}")
def public_page(slug: str, db: Session = Depends(get_db)) -> JSONResponse:
    page = svc.public_page(db, slug)
    if page is None:
        return JSONResponse({"detail": "desk not found"}, status_code=404, headers={"Cache-Control": "no-store"})
    return JSONResponse(page, headers={"Cache-Control": "public, max-age=60, s-maxage=300, stale-while-revalidate=600",
                                       "X-Content-Type-Options": "nosniff", "Vary": "Accept-Encoding"})


@router.post("/public/{slug}/ask")
def ask_public(slug: str, body: AskIn, request: Request, p: Principal | None = Depends(optional_principal),
               db: Session = Depends(get_db)) -> JSONResponse:
    out = asking.ask(db, _public_desk(db, slug), body.text, p.user_id if p else None, _ip(request))
    return JSONResponse(out, headers={"Cache-Control": "no-store"})


@router.get("/public/{slug}/questions/{qid}")
def poll_question(slug: str, qid: str, x_asker_token: str = Header(default=""), p: Principal | None = Depends(optional_principal),
                  db: Session = Depends(get_db)) -> JSONResponse:
    d = _public_desk(db, slug)
    q = queue.asker_lookup(db, d, qid, p.user_id if p else None, x_asker_token)
    return JSONResponse(asking.asker_view(db, d, q), headers={"Cache-Control": "no-store"})


class CheckIn(BaseModel):
    asker_token: str = Field(default="", max_length=200)


@router.post("/public/{slug}/questions/{qid}/check")
def check_question(slug: str, qid: str, body: CheckIn, p: Principal | None = Depends(optional_principal),
                   db: Session = Depends(get_db)) -> JSONResponse:
    """Same as the GET poll, token in the body: browsers on another origin cannot send X-Asker-Token (CORS)."""
    d = _public_desk(db, slug)
    q = queue.asker_lookup(db, d, qid, p.user_id if p else None, body.asker_token)
    return JSONResponse(asking.asker_view(db, d, q), headers={"Cache-Control": "no-store"})


@router.post("/public/{slug}/report", status_code=201)
def report(slug: str, body: ReportIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    d = _public_desk(db, slug)
    return {"report_id": queue.report(db, p.user_id, d, body.reason, body.details, body.question_id)}
