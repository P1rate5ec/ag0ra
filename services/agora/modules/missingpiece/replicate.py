"""Replicate This: replication challenges on a post, paper or registry record, and reproducibility badges."""
from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.notify import notify

from . import service as mp
from .models import ReplicationChallenge, ReplicationResult

SUBJECT_KINDS = {"post", "paper", "registry"}
OUTCOMES = {"replicated", "partially", "not_replicated"}
_HASH = re.compile(r"^(sha256:)?[0-9a-fA-F]{64}$")
BADGE = "reproducible"


def view(c: ReplicationChallenge) -> dict:
    return {"id": c.id, "subject_kind": c.subject_kind, "subject_id": c.subject_id, "owner_id": c.owner_id,
            "title": c.title, "description": c.description, "code_url": c.code_url, "data_url": c.data_url,
            "required_agreeing": c.required_agreeing, "status": c.status, "badges": badges_for(c)}


def open_challenge(db: Session, owner_id: str, subject_kind: str, subject_id: str, title: str, description: str = "",
                   code_url: str = "", data_url: str = "", required_agreeing: int = 2) -> ReplicationChallenge:
    if subject_kind not in SUBJECT_KINDS:
        raise BadRequest("subject_kind must be one of " + ", ".join(sorted(SUBJECT_KINDS)))
    if not title.strip() or not subject_id:
        raise BadRequest("title and subject_id required")
    for url in (code_url, data_url):
        if url and not url.startswith(("https://", "http://")):
            raise BadRequest("links must be http(s)")
    mp.check_text(title, description)
    c = ReplicationChallenge(subject_kind=subject_kind, subject_id=subject_id, owner_id=owner_id, title=title.strip(),
                             description=description, code_url=code_url, data_url=data_url,
                             required_agreeing=max(1, min(required_agreeing, 10)))
    db.add(c)
    db.flush()
    return c


def get(db: Session, challenge_id: str) -> ReplicationChallenge:
    c = db.get(ReplicationChallenge, challenge_id)
    if c is None:
        raise NotFound("challenge not found")
    return c


def list_open(db: Session, viewer_id: str) -> list[dict]:
    blocked = mp.blocked_ids(db, viewer_id)
    rows = db.execute(select(ReplicationChallenge).where(ReplicationChallenge.status == "open")
                      .order_by(ReplicationChallenge.created_at.desc())).scalars().all()
    return [view(c) for c in rows if c.owner_id not in blocked]


def submit_result(db: Session, challenge_id: str, user_id: str, outcome: str, report: str = "",
                  artifact_hashes: list[str] | None = None) -> ReplicationResult:
    c = get(db, challenge_id)
    if c.status != "open":
        raise Conflict("challenge closed")
    if c.owner_id == user_id:
        raise Forbidden("authors cannot replicate their own work")
    if mp.is_blocked(db, c.owner_id, user_id):
        raise NotFound("challenge not found")
    if outcome not in OUTCOMES:
        raise BadRequest("outcome must be one of " + ", ".join(sorted(OUTCOMES)))
    hashes = list(artifact_hashes or [])
    if any(not _HASH.match(h) for h in hashes):
        raise BadRequest("artifact hashes must be SHA-256 hex digests")
    if db.execute(select(ReplicationResult.id).where(ReplicationResult.challenge_id == c.id,
                                                      ReplicationResult.user_id == user_id)).first():
        raise Conflict("you already submitted a result")
    mp.check_text(report)
    r = ReplicationResult(challenge_id=c.id, user_id=user_id, outcome=outcome, report=report,
                          artifact_hashes=[h.lower().removeprefix("sha256:") for h in hashes])
    db.add(r)
    db.flush()
    notify(db, c.owner_id, "missingpiece.replication_result", "A replication result was submitted", c.title,
           {"challenge_id": c.id, "result_id": r.id, "outcome": outcome})
    return r


def results(db: Session, challenge_id: str) -> list[dict]:
    rows = db.execute(select(ReplicationResult).where(ReplicationResult.challenge_id == challenge_id)
                      .order_by(ReplicationResult.created_at)).scalars().all()
    return [{"id": r.id, "user_id": r.user_id, "outcome": r.outcome, "report": r.report,
             "artifact_hashes": r.artifact_hashes, "owner_response": r.owner_response} for r in rows]


def respond_to_result(db: Session, result_id: str, owner_id: str, response: str) -> ReplicationResult:
    r = db.get(ReplicationResult, result_id)
    c = db.get(ReplicationChallenge, r.challenge_id) if r else None
    if r is None or c is None or c.owner_id != owner_id:
        raise NotFound("result not found")
    mp.check_text(response)
    r.owner_response = response
    db.flush()
    notify(db, r.user_id, "missingpiece.replication_response", "The author responded to your replication", c.title,
           {"challenge_id": c.id, "result_id": r.id})
    return r


def close_challenge(db: Session, challenge_id: str, owner_id: str) -> ReplicationChallenge:
    c = get(db, challenge_id)
    if c.owner_id != owner_id:
        raise NotFound("challenge not found")
    c.status = "closed"
    db.flush()
    return c


def _challenge_badges(db: Session, c: ReplicationChallenge) -> list[str]:
    rows = db.execute(select(ReplicationResult).where(ReplicationResult.challenge_id == c.id)).scalars().all()
    agreeing = {r.user_id for r in rows if r.outcome == "replicated" and r.user_id != c.owner_id}
    return [BADGE] if len(agreeing) >= c.required_agreeing else []


def badges_for(c: ReplicationChallenge, db: Session | None = None) -> list[str]:
    from sqlalchemy.orm import object_session
    s = db or object_session(c)
    return _challenge_badges(s, c) if s is not None else []


def subject_badges(db: Session, subject_kind: str, subject_id: str) -> list[str]:
    cs = db.execute(select(ReplicationChallenge).where(ReplicationChallenge.subject_kind == subject_kind,
                                                       ReplicationChallenge.subject_id == subject_id)).scalars().all()
    out: list[str] = []
    for c in cs:
        out += [b for b in _challenge_badges(db, c) if b not in out]
    return out
