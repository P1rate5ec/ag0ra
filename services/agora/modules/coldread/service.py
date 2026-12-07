from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.ids import utcnow
from agora.core.models import GroupMember, User
from agora.core.notify import notify

from .models import CRAssignment, CRReading, CRSubmission, CRVolunteer

WINDOW_SECONDS = 60
ANSWER_DEADLINE_MINUTES = 30
INVITE_TTL_DAYS = 3
MAX_SUBMISSIONS_PER_DAY = 3
MAX_OPENS_PER_DAY = 5
MAX_OPEN_INVITES = 3
MIN_ABSTRACT, MAX_ABSTRACT = 200, 4000
QUESTIONS = ("about", "found", "matters", "confused")
QUESTION_TEXT = {"about": "What is this about?", "found": "What did they find?",
                 "matters": "Why does it matter?", "confused": "What confused you?"}
NOTICE = ("This is an unpublished abstract shared in confidence. Do not copy, share, screenshot or discuss it. "
          "You will see it once, for 60 seconds.")


def _fields(db: Session, uid: str) -> set[str]:
    try:
        from agora.modules.matching import api as m

        return {f.lower() for f in m.fields_of(db, uid)}
    except Exception:  # noqa: BLE001
        return set()


def _ids_via(db: Session, module: str, fn: str, uid: str) -> set[str]:
    try:
        mod = __import__(f"agora.modules.{module}.api", fromlist=["x"])
        return set(getattr(mod, fn)(db, uid))
    except Exception:  # noqa: BLE001
        return set()


def _group_peers(db: Session, uid: str) -> set[str]:
    mine = select(GroupMember.group_id).where(GroupMember.user_id == uid, GroupMember.left_at.is_(None))
    return set(db.execute(select(GroupMember.user_id).where(GroupMember.group_id.in_(mine), GroupMember.left_at.is_(None))).scalars())


def reads_given(db: Session, user_id: str) -> int:
    return db.execute(select(func.count()).select_from(CRAssignment).where(
        CRAssignment.reader_id == user_id, CRAssignment.status == "answered")).scalar_one()


def volunteer(db: Session, user_id: str, active: bool = True) -> dict[str, Any]:
    u = db.get(User, user_id)
    if u is None or u.is_agent:
        raise Forbidden("only humans can volunteer to read")
    row = db.execute(select(CRVolunteer).where(CRVolunteer.user_id == user_id)).scalar_one_or_none()
    if row is None:
        row = CRVolunteer(user_id=user_id)
        db.add(row)
    row.active = active
    db.flush()
    return {"user_id": user_id, "active": row.active}


def submit(db: Session, author_id: str, abstract: str, title: str = "", target: str = "anyone",
           target_field: str = "") -> dict[str, Any]:
    abstract = abstract.strip()
    if not MIN_ABSTRACT <= len(abstract) <= MAX_ABSTRACT:
        raise BadRequest(f"abstract must be {MIN_ABSTRACT}-{MAX_ABSTRACT} characters")
    if target not in ("anyone", "outside_field", "field") or (target == "field" and not target_field.strip()):
        raise BadRequest("invalid target")
    day = db.execute(select(func.count()).select_from(CRSubmission).where(
        CRSubmission.author_id == author_id, CRSubmission.created_at >= utcnow() - timedelta(days=1))).scalar_one()
    if day >= MAX_SUBMISSIONS_PER_DAY:
        raise HTTPException(429, "submission limit reached; try again tomorrow")
    digest = hashlib.sha256(json.dumps({"title": title, "abstract": abstract}, sort_keys=True).encode()).hexdigest()
    seal_id = None
    try:  # priority timestamp BEFORE any stranger sees the text
        from agora.modules.seal import api as seal_api

        seal_id = seal_api.seal_hash(db, author_id, digest, "coldread_abstract", {"title": title[:100]})["seal_id"]
    except Exception:  # noqa: BLE001
        seal_id = None
    wanted = min(5, 2 + reads_given(db, author_id))  # give three, get five
    sub = CRSubmission(author_id=author_id, title=title, abstract=abstract, abstract_hash=digest, seal_id=seal_id,
                       target=target, target_field=target_field.strip(), readers_wanted=wanted)
    db.add(sub)
    db.flush()
    invited = match_readers(db, sub.id)
    return author_view(db, sub.id, author_id) | {"invited": invited}


def match_readers(db: Session, submission_id: str) -> int:
    """Invite volunteers outside the author's groups and connections (and outside/inside the field when asked)."""
    sub = db.get(CRSubmission, submission_id)
    if sub is None or sub.status != "open":
        return 0
    have = db.execute(select(CRAssignment.reader_id).where(
        CRAssignment.submission_id == sub.id, CRAssignment.status.in_(("invited", "opened", "answered")))).scalars().all()
    need = sub.readers_wanted - len(have)
    if need <= 0:
        return 0
    ever = set(db.execute(select(CRAssignment.reader_id).where(CRAssignment.submission_id == sub.id)).scalars())
    excluded = {sub.author_id} | ever | _group_peers(db, sub.author_id) | _ids_via(db, "requests", "connections_of", sub.author_id)
    excluded |= _ids_via(db, "moderation", "blocked_ids", sub.author_id)
    afields = _fields(db, sub.author_id)
    pool = db.execute(select(CRVolunteer.user_id).where(CRVolunteer.active.is_(True)).order_by(CRVolunteer.user_id)).scalars().all()
    scored: list[tuple[int, str]] = []
    for uid in pool:
        if uid in excluded:
            continue
        u = db.get(User, uid)
        if u is None or u.status != "active" or u.is_agent:
            continue
        rf = _fields(db, uid)
        if sub.target == "outside_field" and rf & afields:
            continue
        if sub.target == "field" and sub.target_field.lower() not in rf:
            continue
        open_inv = db.execute(select(func.count()).select_from(CRAssignment).where(
            CRAssignment.reader_id == uid, CRAssignment.status.in_(("invited", "opened")))).scalar_one()
        if open_inv >= MAX_OPEN_INVITES:
            continue
        scored.append((open_inv, uid))
    scored.sort()
    n = 0
    for _, uid in scored[:need]:
        a = CRAssignment(submission_id=sub.id, reader_id=uid)
        db.add(a)
        db.flush()
        notify(db, uid, "coldread.invited", "A stranger would like a 60-second cold read",
               "You will see an unpublished abstract once, for 60 seconds, in confidence.", {"assignment_id": a.id})
        n += 1
    return n


def _assignment(db: Session, assignment_id: str, user_id: str) -> CRAssignment:
    a = db.get(CRAssignment, assignment_id)
    if a is None or a.reader_id != user_id:
        raise NotFound("read not found")
    return a


def invitations(db: Session, user_id: str) -> list[dict]:
    rows = db.execute(select(CRAssignment).where(CRAssignment.reader_id == user_id,
                                                 CRAssignment.status.in_(("invited", "opened"))).order_by(CRAssignment.created_at)).scalars()
    out = []
    for a in rows:
        item: dict[str, Any] = {"assignment_id": a.id, "status": a.status, "window_seconds": WINDOW_SECONDS, "notice": NOTICE}
        if a.status == "opened" and a.opened_at is not None:  # read already shown: the answer form can come back
            opened = a.opened_at.replace(tzinfo=None)
            item |= {"questions": QUESTION_TEXT,
                     "answer_deadline": (opened + timedelta(minutes=ANSWER_DEADLINE_MINUTES)).isoformat()}
        out.append(item)
    return out


def open_read(db: Session, assignment_id: str, user_id: str, ack: bool, now: datetime | None = None) -> dict[str, Any]:
    now = now or utcnow()
    a = _assignment(db, assignment_id, user_id)
    if not ack:
        raise BadRequest("you must accept the confidentiality notice")
    if a.status != "invited":
        raise Conflict("this read was already opened; the text is never shown twice")
    if now - a.created_at.replace(tzinfo=now.tzinfo) > timedelta(days=INVITE_TTL_DAYS):
        a.status = "expired"
        raise Conflict("this invitation expired")
    opens = db.execute(select(func.count()).select_from(CRAssignment).where(
        CRAssignment.reader_id == user_id, CRAssignment.opened_at >= now - timedelta(days=1))).scalar_one()
    if opens >= MAX_OPENS_PER_DAY:
        raise HTTPException(429, "daily read limit reached")
    sub = db.get(CRSubmission, a.submission_id)
    if sub is None or sub.status != "open":
        raise NotFound("read not found")
    a.status, a.ack_confidentiality, a.opened_at = "opened", True, now
    db.flush()
    return {"assignment_id": a.id, "title": sub.title, "text": sub.abstract, "window_seconds": WINDOW_SECONDS,
            "answer_opens_at": (now + timedelta(seconds=WINDOW_SECONDS)).isoformat(),
            "answer_deadline": (now + timedelta(minutes=ANSWER_DEADLINE_MINUTES)).isoformat(), "notice": NOTICE,
            "questions": QUESTION_TEXT}


def answer(db: Session, assignment_id: str, user_id: str, answers: dict[str, str], now: datetime | None = None) -> dict[str, Any]:
    now = now or utcnow()
    a = _assignment(db, assignment_id, user_id)
    if a.status == "answered":
        raise Conflict("already answered")
    if a.status != "opened" or a.opened_at is None:
        raise Conflict("open the read first")
    opened = a.opened_at.replace(tzinfo=now.tzinfo)
    if now < opened + timedelta(seconds=WINDOW_SECONDS):
        raise Forbidden("the 60-second window has not closed yet")
    if now > opened + timedelta(minutes=ANSWER_DEADLINE_MINUTES):
        a.status = "expired"
        db.flush()
        raise Conflict("the answer deadline passed")
    clean = {}
    for q in QUESTIONS:
        v = (answers.get(q) or "").strip()
        if len(v) < 3 or len(v) > 2000:
            raise BadRequest(f"answer '{q}' must be 3-2000 characters")
        clean[q] = v
    try:
        from agora.modules.moderation import api as mod

        ok, why = mod.check_text(" ".join(clean.values()))
        if not ok:
            raise BadRequest("text not allowed: " + ", ".join(why))
    except ImportError:
        pass
    n = db.execute(select(func.count()).select_from(CRReading).where(CRReading.submission_id == a.submission_id)).scalar_one()
    db.add(CRReading(submission_id=a.submission_id, assignment_id=a.id, label=f"Reader {n + 1}", understood=clean))
    a.status, a.answered_at = "answered", now
    db.flush()
    sub = db.get(CRSubmission, a.submission_id)
    if sub:
        notify(db, sub.author_id, "coldread.reading", "A cold reading arrived", "", {"submission_id": sub.id})
    return {"ok": True}


def _own_sub(db: Session, sub_id: str, user_id: str) -> CRSubmission:
    s = db.get(CRSubmission, sub_id)
    if s is None or s.author_id != user_id:
        raise NotFound("submission not found")
    return s


def author_view(db: Session, sub_id: str, user_id: str) -> dict[str, Any]:
    s = _own_sub(db, sub_id, user_id)
    rows = db.execute(select(CRReading).where(CRReading.submission_id == s.id).order_by(CRReading.created_at, CRReading.id)).scalars().all()
    pending = db.execute(select(func.count()).select_from(CRAssignment).where(
        CRAssignment.submission_id == s.id, CRAssignment.status.in_(("invited", "opened")))).scalar_one()
    asg = {a.id: a for a in db.execute(select(CRAssignment).where(CRAssignment.submission_id == s.id)).scalars()}
    return {"id": s.id, "title": s.title, "target": s.target, "target_field": s.target_field, "status": s.status,
            "abstract_hash": s.abstract_hash, "seal_id": s.seal_id, "readers_wanted": s.readers_wanted, "pending_readers": pending,
            "readings": [{"id": r.id, "label": r.label if not r.ai else "AI reader (not a person)", "ai": r.ai,
                          "understood": r.understood,
                          "helpful": asg[r.assignment_id].helpful if r.assignment_id in asg else None} for r in rows],
            "comparison": s.comparison, "comparison_by": s.comparison_by,
            "note": "Readings are private to you and anonymous. Comparison is machine-generated and may be wrong."}


def mark_helpful(db: Session, reading_id: str, author_id: str, helpful: bool, note: str = "") -> dict[str, Any]:
    r = db.get(CRReading, reading_id)
    s = db.get(CRSubmission, r.submission_id) if r else None
    if r is None or s is None or s.author_id != author_id:
        raise NotFound("reading not found")
    if r.ai or r.assignment_id is None:
        raise BadRequest("AI readers do not earn assists")
    a = db.get(CRAssignment, r.assignment_id)
    if a is None or a.reader_id is None:
        raise NotFound("reading not found")
    if a.helpful is not None:
        raise Conflict("already marked")
    a.helpful = helpful
    if helpful:
        text = note.strip() or ("Read my unpublished abstract cold in 60 seconds and wrote down what they understood; "
                                "their answers showed me which sentences needed rewriting.")
        try:
            from agora.modules.assists import api as assists_api

            a.assist_id = assists_api.give(db, author_id, a.reader_id, text, "other", s.id)["id"]
        except Exception as exc:  # noqa: BLE001
            events.publish(db, "coldread.assist_failed", {"submission_id": s.id, "reason": str(getattr(exc, "detail", exc))[:100]})
    db.flush()
    return {"helpful": helpful, "assist_created": a.assist_id is not None}


def delete_submission(db: Session, sub_id: str, user_id: str) -> None:
    s = _own_sub(db, sub_id, user_id)
    _purge(db, s)


def _purge(db: Session, s: CRSubmission) -> None:
    for r in db.execute(select(CRReading).where(CRReading.submission_id == s.id)).scalars():
        db.delete(r)
    for a in db.execute(select(CRAssignment).where(CRAssignment.submission_id == s.id)).scalars():
        db.delete(a)
    db.delete(s)


def maintenance(db: Session, now: datetime | None = None) -> dict[str, int]:
    """Expire stale invitations and refill readers."""
    now = now or utcnow()
    n = 0
    for a in db.execute(select(CRAssignment).where(CRAssignment.status.in_(("invited", "opened")))).scalars():
        cutoff = a.created_at.replace(tzinfo=now.tzinfo) + timedelta(days=INVITE_TTL_DAYS)
        stale_open = a.status == "opened" and a.opened_at and now > a.opened_at.replace(tzinfo=now.tzinfo) + timedelta(minutes=ANSWER_DEADLINE_MINUTES)
        if (a.status == "invited" and now > cutoff) or stale_open:
            a.status = "expired"
            n += 1
    db.flush()
    refilled = sum(match_readers(db, sid) for sid in db.execute(select(CRSubmission.id).where(CRSubmission.status == "open")).scalars().all())
    return {"expired": n, "invited": refilled}


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    subs = db.execute(select(CRSubmission).where(CRSubmission.author_id == user_id)).scalars().all()
    reads = db.execute(select(CRAssignment).where(CRAssignment.reader_id == user_id)).scalars().all()
    return {"submissions": [author_view(db, s.id, user_id) | {"abstract": s.abstract} for s in subs],
            "reads": [{"assignment_id": a.id, "status": a.status, "opened_at": a.opened_at.isoformat() if a.opened_at else None} for a in reads]}


def delete_user_data(db: Session, user_id: str) -> int:
    n = 0
    for s in db.execute(select(CRSubmission).where(CRSubmission.author_id == user_id)).scalars().all():
        _purge(db, s)
        n += 1
    for a in db.execute(select(CRAssignment).where(CRAssignment.reader_id == user_id)).scalars().all():
        a.reader_id = None  # keep the author's reading, drop the link to the person
        if a.status in ("invited", "opened"):
            a.status = "expired"
        n += 1
    for v in db.execute(select(CRVolunteer).where(CRVolunteer.user_id == user_id)).scalars().all():
        db.delete(v)
        n += 1
    return n


