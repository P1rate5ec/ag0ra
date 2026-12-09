"""Personal safety routes, included into the moderation router (/v1/moderation/...)."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.auth import Principal, require_human, require_member_human
from agora.core.db import get_db
from agora.core.models import User

from . import safety, service
from .models import Appeal, ModAction, Report

router = APIRouter()

# What a reporter may learn about their report: a coarse outcome, never who decided or their notes.
OUTCOMES = {"dismiss": "no_action", "warn": "warning", "remove_content": "content_removed", "suspend": "account_action",
            "ban": "account_action"}
STATUS = {"open": "received", "assigned": "in_review", "awaiting_second": "in_review", "resolved": "resolved"}
_USER_KINDS = ("user", "profile", "agent")


class MutedWordIn(BaseModel):
    phrase: str = Field(min_length=1, max_length=100)
    duration: Literal["1d", "7d", "30d", "forever"] = "forever"


class ContactPrefsIn(BaseModel):
    allow: Literal["everyone", "fields", "groups", "nobody"]
    outside: Literal["filter", "refuse"] = "filter"


def _names(db: Session, ids: list[str]) -> dict[str, str]:
    if not ids:
        return {}
    return {u.id: u.display_name or "Member" for u in db.execute(select(User).where(User.id.in_(ids))).scalars()}


def _people(db: Session, rows: list[tuple[str, object]]) -> list[dict]:
    names = _names(db, [uid for uid, _ in rows])
    return [{"user_id": uid, "display_name": names.get(uid, "Member"), "created_at": at} for uid, at in rows]


def _limit(db: Session, user_id: str, action: str) -> None:
    if not service.allow_action(db, user_id, action, 200, 3600):
        raise HTTPException(429, "too many changes, try again later")


# ---- mutes
@router.get("/mutes")
def list_mutes(p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> list[dict]:
    return _people(db, [(m.muted_id, m.created_at) for m in safety.mutes_by(db, p.user_id)])


@router.post("/mutes/{user_id}", status_code=201)
def add_mute(user_id: str, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    _limit(db, p.user_id, "mute")
    row = safety.mute(db, p.user_id, user_id)
    return {"user_id": row.muted_id, "created_at": row.created_at}


@router.delete("/mutes/{user_id}")
def remove_mute(user_id: str, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    return {"removed": safety.unmute(db, p.user_id, user_id)}


# ---- restricts
@router.get("/restricts")
def list_restricts(p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> list[dict]:
    return _people(db, [(r.restricted_id, r.created_at) for r in safety.restricts_by(db, p.user_id)])


@router.post("/restricts/{user_id}", status_code=201)
def add_restrict(user_id: str, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    _limit(db, p.user_id, "restrict")
    row = safety.restrict(db, p.user_id, user_id)
    return {"user_id": row.restricted_id, "created_at": row.created_at}


@router.delete("/restricts/{user_id}")
def remove_restrict(user_id: str, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    return {"removed": safety.unrestrict(db, p.user_id, user_id)}


# ---- muted words
def _word(w) -> dict:
    return {"id": w.id, "phrase": w.phrase, "expires_at": w.expires_at, "created_at": w.created_at}


@router.get("/muted-words")
def list_words(p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> list[dict]:
    return [_word(w) for w in safety.muted_word_rows(db, p.user_id)]


@router.post("/muted-words", status_code=201)
def add_word(body: MutedWordIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    _limit(db, p.user_id, "muted_word")
    return _word(safety.add_muted_word(db, p.user_id, body.phrase, body.duration))


@router.delete("/muted-words/{word_id}")
def remove_word(word_id: str, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    return {"removed": safety.remove_muted_word(db, p.user_id, word_id)}


# ---- contact preferences
@router.get("/contact-prefs")
def get_prefs(p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return safety.contact_prefs(db, p.user_id)


@router.put("/contact-prefs")
def put_prefs(body: ContactPrefsIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    return safety.set_contact_prefs(db, p.user_id, body.allow, body.outside)


# ---- my reports (status and outcome category only)
@router.get("/reports/mine")
def my_reports(p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> list[dict]:
    rows = db.execute(select(Report).where(Report.reporter_id == p.user_id).order_by(Report.created_at.desc()).limit(200)).scalars()
    return [{"id": r.id, "kind": r.target_kind, "target_id": r.target_id, "reason": r.reason, "status": STATUS.get(r.status, r.status),
             "outcome": OUTCOMES.get(r.resolution or "") if r.status == "resolved" else None, "created_at": r.created_at}
            for r in rows]


def action_detail(db: Session, a: ModAction) -> dict:
    """An action against me, with its reason category, the content affected (if any) and my appeal's status."""
    rep = db.get(Report, a.report_id) if a.report_id else None
    ap = db.execute(select(Appeal).where(Appeal.action_id == a.id)).scalar_one_or_none()
    content = None
    if rep is not None and rep.target_kind not in _USER_KINDS:
        content = {"kind": rep.target_kind, "target_id": rep.target_id}
    return {"id": a.id, "kind": a.kind, "reason": a.reason, "active": a.active, "created_at": a.created_at,
            "reason_category": rep.reason if rep is not None else "other", "content": content,
            "appeal": {"id": ap.id, "status": ap.status, "decision_note": ap.decision_note} if ap is not None else None}
