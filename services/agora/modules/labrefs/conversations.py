"""Inquiries, private invites and the time-limited Q&A threads."""
from __future__ import annotations

import logging
import secrets
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.errors import BadRequest, Conflict, NotFound
from agora.core.ids import utcnow
from agora.core.notify import notify

from . import service as s
from .models import Inquiry, Invite, Lab, Message, Thread

log = logging.getLogger("agora.labrefs")


def _pid() -> str:
    return "p_" + secrets.token_hex(8)


def open_inquiry(db: Session, candidate_id: str, lab_id: str) -> Inquiry:
    lab = s.get_lab(db, lab_id)
    persona = s._require_persona(db, candidate_id)
    existing = db.execute(select(Inquiry).where(Inquiry.lab_id == lab_id, Inquiry.candidate_id == candidate_id,
                                                Inquiry.status == "open")).scalar_one_or_none()
    if existing is not None:
        raise Conflict("you already have an open inquiry about this lab")
    members = s.eligible_members(db, lab, candidate_id)
    if len(members) < s.MIN_POOL:
        raise Conflict("not enough verified former members to keep responders anonymous")
    if not s._rate_ok(db, candidate_id, "inquiry", 3, 86400):
        raise Conflict("too many inquiries today; try again tomorrow")
    inq = Inquiry(lab_id=lab_id, candidate_id=candidate_id, expires_at=utcnow() + timedelta(days=s.INQUIRY_DAYS))
    db.add(inq)
    db.flush()
    for uid in members:
        inv = Invite(inquiry_id=inq.id, member_id=uid)
        db.add(inv)
        db.flush()
        notify(db, uid, "labrefs.invite", "Someone considering a lab you were part of would like to ask you questions",
               "Answer privately under your pen name, or decline. Nobody is told either way.", {"invite_id": inv.id})
    events.publish(db, "labrefs.inquiry_opened", {"inquiry_id": inq.id})  # no user ids in the event
    _ = persona
    return inq


def _get_inquiry(db: Session, user_id: str, inquiry_id: str) -> Inquiry:
    inq = db.get(Inquiry, inquiry_id)
    if inq is None or inq.candidate_id != user_id:
        raise NotFound(s.NOT_FOUND)
    return inq


def inquiry_view(db: Session, user_id: str, inquiry_id: str) -> dict[str, Any]:
    inq = _get_inquiry(db, user_id, inquiry_id)
    lab = db.get(Lab, inq.lab_id)
    threads = db.execute(select(Thread).where(Thread.inquiry_id == inq.id)).scalars().all()
    # Order by the random participant id, never by acceptance time.
    ordered = sorted(threads, key=lambda t: t.member_pid)
    return {"id": inq.id, "lab": s.lab_view(lab) if lab else None, "lab_name": lab.name if lab else "", "status": inq.status,
            "expires_at": inq.expires_at.isoformat(), "threads": [thread_view(db, user_id, t.id) for t in ordered]}


def my_inquiries(db: Session, user_id: str) -> list[dict[str, Any]]:
    rows = db.execute(select(Inquiry).where(Inquiry.candidate_id == user_id)).scalars().all()
    return [inquiry_view(db, user_id, r.id) for r in rows]


def close_inquiry(db: Session, user_id: str, inquiry_id: str) -> None:
    inq = _get_inquiry(db, user_id, inquiry_id)
    inq.status = "closed"
    for t in db.execute(select(Thread).where(Thread.inquiry_id == inq.id)).scalars():
        t.status = "closed"
    db.flush()


def inbox(db: Session, member_id: str) -> list[dict[str, Any]]:
    out = []
    invites = db.execute(select(Invite).where(Invite.member_id == member_id, Invite.status == "pending")).scalars().all()
    for inv in invites:
        inq = db.get(Inquiry, inv.inquiry_id)
        if inq is None or inq.status != "open" or s._aware(inq.expires_at) < utcnow():
            continue
        lab = db.get(Lab, inq.lab_id)
        cand = s._persona(db, inq.candidate_id) or {"pen_name": "(pen name withdrawn)", "badges": []}
        out.append({"invite_id": inv.id, "lab": s.lab_view(lab) if lab else None, "candidate": cand,
                    "title": f"{cand.get('pen_name') or 'A candidate'} asks about {lab.name if lab else 'a lab'}",
                    "status": inv.status,
                    "questions": s.QUESTIONS})
    return out


def respond_invite(db: Session, member_id: str, invite_id: str, accept: bool) -> dict[str, Any]:
    inv = db.get(Invite, invite_id)
    inq = db.get(Inquiry, inv.inquiry_id) if inv is not None else None
    if inv is None or inq is None or inv.member_id != member_id or inv.status != "pending" or inq.status != "open":
        raise NotFound(s.NOT_FOUND)
    if not accept:
        inv.status = "declined"
        db.flush()
        return {"status": "declined"}
    member_persona = s._require_persona(db, member_id)
    cand_persona = s._persona(db, inq.candidate_id)
    if cand_persona is None or s._blocked(db, member_id, inq.candidate_id):
        raise NotFound(s.NOT_FOUND)
    t = Thread(inquiry_id=inq.id, candidate_id=inq.candidate_id, member_id=member_id, candidate_pid=_pid(),
               member_pid=_pid(), candidate_persona=cand_persona, member_persona=member_persona,
               expires_at=utcnow() + timedelta(days=s.THREAD_DAYS))
    db.add(t)
    db.flush()
    inv.status, inv.thread_id = "accepted", t.id
    db.flush()
    notify(db, inq.candidate_id, "labrefs.thread", "A verified former member agreed to talk", "", {"inquiry_id": inq.id})
    return {"status": "accepted", "thread_id": t.id}


def _thread_for(db: Session, user_id: str, thread_id: str) -> tuple[Thread, str]:
    t = db.get(Thread, thread_id)
    if t is None or user_id not in (t.candidate_id, t.member_id):
        raise NotFound(s.NOT_FOUND)
    return t, ("candidate" if user_id == t.candidate_id else "member")


def _is_open(t: Thread) -> bool:
    return t.status == "open" and s._aware(t.expires_at) >= utcnow()


def thread_view(db: Session, user_id: str, thread_id: str) -> dict[str, Any]:
    t, role = _thread_for(db, user_id, thread_id)
    me = t.candidate_pid if role == "candidate" else t.member_pid
    other_role = "member" if role == "candidate" else "candidate"
    other = {"pid": t.member_pid if role == "candidate" else t.candidate_pid, "role": other_role,
             **(t.member_persona if role == "candidate" else t.candidate_persona)}
    if other_role == "member":
        other["verified"] = "Verified member of this lab"  # never the evidence type
    roles = {t.candidate_pid: "candidate", t.member_pid: "member"}
    msgs = db.execute(select(Message).where(Message.thread_id == t.id).order_by(Message.created_at)).scalars()
    lab = db.get(Lab, db.get(Inquiry, t.inquiry_id).lab_id) if db.get(Inquiry, t.inquiry_id) else None
    return {"id": t.id, "lab": s.lab_view(lab) if lab else None, "you": {"pid": me, "role": role},
            "counterpart": other, "questions": s.QUESTIONS, "answers": t.answers or None,
            "free_text_open": bool(t.answers), "status": "open" if _is_open(t) else "closed",
            "expires_at": t.expires_at.isoformat(), "disclaimer": s.DISCLAIMER,
            "messages": [{"id": m.id, "author": m.author_pid, "role": roles.get(m.author_pid, "unknown"),
                          "body": m.body, "created_at": m.created_at.isoformat()} for m in msgs]}


def submit_answers(db: Session, user_id: str, thread_id: str, answers: dict[str, Any]) -> None:
    t, role = _thread_for(db, user_id, thread_id)
    if role != "member":
        raise NotFound(s.NOT_FOUND)
    if not _is_open(t):
        raise Conflict("conversation closed")
    clean: dict[str, Any] = {}
    for q in s.SCALE_QUESTIONS:
        v = answers.get(q)
        if not isinstance(v, int) or not 1 <= v <= 5:
            raise BadRequest(f"{q} must be a whole number from 1 to 5")
        clean[q] = v
    if answers.get("would_join_again") not in s.JOIN_AGAIN:
        raise BadRequest("would_join_again must be yes, no or unsure")
    clean["would_join_again"] = answers["would_join_again"]
    t.answers = clean
    db.flush()


def post_message(db: Session, user_id: str, thread_id: str, body: str) -> dict[str, Any]:
    t, role = _thread_for(db, user_id, thread_id)
    if s._blocked(db, t.candidate_id, t.member_id):
        t.status = "closed"
        db.flush()
        raise Conflict("conversation closed")
    if not _is_open(t):
        raise Conflict("conversation closed")
    if not t.answers:
        raise Conflict("free text opens after the structured questions are answered")
    body = (body or "").strip()
    if not body or len(body) > 4000:
        raise BadRequest("message must be 1 to 4000 characters")
    s._check_text(body)
    if not s._rate_ok(db, user_id, "message", 30, 3600):
        raise Conflict("too many messages; slow down")
    pid = t.candidate_pid if role == "candidate" else t.member_pid
    m = Message(thread_id=t.id, author_pid=pid, body=body, created_at=utcnow())
    db.add(m)
    db.flush()
    notify(db, t.member_id if role == "candidate" else t.candidate_id, "labrefs.message", "New private message", "",
           {"thread_id": t.id})
    return {"id": m.id, "author": pid}


def report_thread(db: Session, user_id: str, thread_id: str, reason: str, close: bool) -> dict[str, Any]:
    t, _role = _thread_for(db, user_id, thread_id)
    try:
        from agora.modules.moderation import api as mod_api

        mod_api.report(db, user_id, "other", f"labrefs_thread:{t.id}", reason[:200] or "abuse")
    except Exception:  # noqa: BLE001 - moderation missing: keep the local close below
        log.warning("labrefs: moderation report failed")
    if close:
        t.status = "closed"
    db.flush()
    return {"reported": True}


def delete_for_user(db: Session, user_id: str) -> None:
    threads = db.execute(select(Thread).where((Thread.candidate_id == user_id) | (Thread.member_id == user_id))).scalars().all()
    for t in threads:
        db.execute(delete(Message).where(Message.thread_id == t.id))
        db.execute(delete(Invite).where(Invite.thread_id == t.id))
        db.delete(t)
    for inq in db.execute(select(Inquiry).where(Inquiry.candidate_id == user_id)).scalars().all():
        db.execute(delete(Invite).where(Invite.inquiry_id == inq.id))
        db.delete(inq)
    db.execute(delete(Invite).where(Invite.member_id == user_id))
    db.flush()
