"""The author's side: escalation queue, answering, digests, stats, abuse controls."""
from __future__ import annotations

import hashlib
import re
from collections import Counter
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agora.core import embeddings, notify
from agora.core.errors import BadRequest, Forbidden, NotFound
from agora.core.ids import utcnow

from . import service as svc
from .models import Desk, DeskQuestion, DeskStaff

QUEUE_STATES = ("escalated", "resolved", "answered", "dismissed", "hidden")


def _staff_ids(db: Session, desk: Desk) -> list[str]:
    ids = [desk.owner_id] + [s.user_id for s in db.execute(select(DeskStaff).where(DeskStaff.desk_id == desk.id)).scalars()]
    return list(dict.fromkeys(ids))


def _snip(text: str, n: int = 140) -> str:
    return text if len(text) <= n else text[: n - 1] + "..."


def escalate(db: Session, desk: Desk, q: DeskQuestion, reason: str) -> None:
    q.status, q.escalation_reason = "escalated", reason
    if not desk.away and desk.digest == "instant":
        for uid in _staff_ids(db, desk):
            notify.notify(db, uid, "frontdesk.question", "A reader asked your paper's desk something it could not answer",
                          _snip(q.text), {"desk_id": desk.id, "question_id": q.id})
        q.notified_at = utcnow()


def flush_digest(db: Session, desk: Desk) -> int:
    """One notification covering every escalated question not yet announced. Skipped while away."""
    if desk.away:
        return 0
    rows = list(db.execute(select(DeskQuestion).where(
        DeskQuestion.desk_id == desk.id, DeskQuestion.status == "escalated", DeskQuestion.notified_at.is_(None))
        .order_by(DeskQuestion.created_at)).scalars())
    if not rows:
        return 0
    for uid in _staff_ids(db, desk):
        notify.notify(db, uid, "frontdesk.question", f"{len(rows)} reader question(s) waiting at your desk",
                      _snip(rows[0].text), {"desk_id": desk.id, "question_ids": [r.id for r in rows], "digest": True})
    now = utcnow()
    for r in rows:
        r.notified_at = now
    desk.last_digest_at = now
    db.flush()
    return len(rows)


def send_due_digests(db: Session) -> int:
    """Scheduler hook: daily-digest desks at most once per 24 hours."""
    cutoff = utcnow() - timedelta(hours=24)
    total = 0
    for d in db.execute(select(Desk).where(Desk.digest == "daily", Desk.status == "active", Desk.away.is_(False))).scalars():
        if d.last_digest_at is None or d.last_digest_at <= cutoff:
            total += flush_digest(db, d)
    return total


def staff_question_view(q: DeskQuestion) -> dict[str, Any]:
    return {"id": q.id, "text": q.text, "status": q.status, "answer": q.answer, "answered_by": q.answered_by,
            "draft_answer": q.draft_answer, "escalation_reason": q.escalation_reason, "confidence": q.confidence,
            "ask_count": q.ask_count, "published": q.published, "asker_is_member": q.asker_id is not None,
            "created_at": q.created_at.isoformat() if q.created_at else None}


def list_questions(db: Session, desk: Desk, status: str | None) -> list[dict[str, Any]]:
    stmt = select(DeskQuestion).where(DeskQuestion.desk_id == desk.id)
    if status:
        if status not in QUEUE_STATES:
            raise BadRequest(f"status must be one of {', '.join(QUEUE_STATES)}")
        stmt = stmt.where(DeskQuestion.status == status)
    return [staff_question_view(q) for q in db.execute(stmt.order_by(DeskQuestion.created_at.desc()).limit(200)).scalars()]


def get_question(db: Session, desk: Desk, qid: str) -> DeskQuestion:
    q = db.get(DeskQuestion, qid)
    if q is None or q.desk_id != desk.id:
        raise NotFound("question not found")
    return q


def author_answer(db: Session, desk: Desk, q: DeskQuestion, user_id: str, text: str, save_as_note: bool = False,
                  note_title: str = "", quotable: bool = False, publish: bool = False) -> dict[str, Any]:
    if q.status not in ("escalated", "dismissed"):
        raise BadRequest("this question is not waiting for an author answer")
    text = text.strip()
    if not text:
        raise BadRequest("answer is empty")
    svc.check(text, "answer")
    q.answer, q.answered_by, q.status = text[:4000], "author", "resolved"
    q.answered_at, q.answered_by_user, q.published = utcnow(), user_id, publish
    if q.asker_id:
        notify.notify(db, q.asker_id, "frontdesk.answer", "The author answered your question", _snip(text),
                      {"desk_id": desk.id, "question_id": q.id, "slug": desk.slug})
    note_id = None
    if save_as_note:
        note_id = save_note(db, desk, q, user_id, note_title, quotable).id
    db.flush()
    return {**staff_question_view(q), "note_id": note_id}


def save_note(db: Session, desk: Desk, q: DeskQuestion, user_id: str, title: str = "", quotable: bool = False):
    if q.status != "resolved":
        raise BadRequest("answer the question first")
    body = f"Q: {q.text}\nA: {q.answer}"
    return svc.add_note(db, desk, user_id, title or _snip(q.text, 80), body, "faq", quotable, q.id)


def set_published(db: Session, q: DeskQuestion, published: bool) -> None:
    if published and q.status not in ("answered", "resolved"):
        raise BadRequest("only answered questions can be published")
    q.published = published
    db.flush()


def dismiss(db: Session, q: DeskQuestion) -> None:
    if q.status != "escalated":
        raise BadRequest("only waiting questions can be dismissed")
    q.status = "dismissed"
    db.flush()


def asker_lookup(db: Session, desk: Desk, qid: str, user_id: str | None, token: str) -> DeskQuestion:
    q = get_question(db, desk, qid)
    ok = bool(user_id and q.asker_id == user_id) or bool(
        token and q.token_hash and q.token_hash == hashlib.sha256(token.encode()).hexdigest())
    if not ok or q.status == "hidden":
        raise NotFound("question not found")
    return q


_STOP = {"what", "which", "does", "did", "how", "can", "could", "would", "you", "your", "the", "paper", "used", "about", "there"}


def stats(db: Session, desk: Desk) -> dict[str, Any]:
    rows = list(db.execute(select(DeskQuestion).where(DeskQuestion.desk_id == desk.id)).scalars())
    waiting = [r for r in rows if r.status in ("escalated", "dismissed") or r.answered_by == "author"]
    words = Counter(w for r in waiting for w in set(embeddings.tokenize(r.text)) if w not in _STOP and not re.fullmatch(r"\d+", w))
    return {
        "asked": len(rows),
        "answered_by_desk": sum(1 for r in rows if r.answered_by == "desk"),
        "escalated": sum(1 for r in rows if r.escalation_reason),
        "waiting_for_author": sum(1 for r in rows if r.status == "escalated"),
        "answered_by_author": sum(1 for r in rows if r.answered_by == "author"),
        "top_unanswered_themes": [{"term": w, "count": c} for w, c in words.most_common(8) if c >= 1],
    }


# ------------------------------------------------------------------ abuse controls
def report(db: Session, reporter_id: str, desk: Desk, reason: str, details: str, question_id: str | None) -> str:
    target = f"frontdesk:desk:{desk.id}"
    if question_id:
        q = get_question(db, desk, question_id)
        q.report_count += 1
        target = f"frontdesk:question:{q.id}"
    else:
        desk.report_count += 1
    try:
        from agora.modules.moderation import api as mod
        rid = mod.report(db, reporter_id, "other", target, reason[:100], details[:2000])
    except ImportError:
        rid = ""
    db.flush()
    return rid


def moderate_desk(db: Session, desk: Desk, action: str, reason: str = "") -> Desk:
    if action == "takedown":
        desk.status, desk.takedown_reason = "taken_down", reason[:500]
    elif action == "restore":
        desk.status = "active" if desk.verified else "pending_verification"
    elif action == "verify":
        desk.verified, desk.verification_method, desk.status = True, "moderator", "active"
    else:
        raise Forbidden("unknown action")
    db.flush()
    return desk


def hide_question(db: Session, q: DeskQuestion) -> None:
    q.status, q.published = "hidden", False
    db.flush()


def count_waiting(db: Session, desk: Desk) -> int:
    return db.execute(select(func.count()).select_from(DeskQuestion).where(
        DeskQuestion.desk_id == desk.id, DeskQuestion.status == "escalated")).scalar_one()
