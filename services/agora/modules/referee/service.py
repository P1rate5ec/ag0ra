"""Forgetful Referee control plane: propose, agree the exact questions, submit secrets, run once, deliver, erase."""
from __future__ import annotations

import hashlib
import inspect
import json
import os
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.groups import member_ids, membership
from agora.core.ids import utcnow
from agora.core.models import Group, User
from agora.core.notify import notify

from . import keys
from .models import RefereeAudit, RefereeSecret, RefereeSession
from .runner import get_runner, validate_output
from .screening import screen_questions

MAX_SECRET_CHARS = 100_000


def cooldown_days() -> int:
    return int(os.environ.get("AGORA_REFEREE_COOLDOWN_DAYS", "14"))


def aware(dt: datetime | None) -> datetime | None:
    return dt.replace(tzinfo=timezone.utc) if dt is not None and dt.tzinfo is None else dt  # noqa: UP017


def iso(dt: datetime | None) -> str | None:
    return aware(dt).isoformat() if dt else None  # type: ignore[union-attr]


def audit(db: Session, session_id: str, actor_id: str, action: str, data: dict | None = None) -> None:
    db.add(RefereeAudit(session_id=session_id, actor_id=actor_id, action=action, data=data or {}))


# ---- parties -------------------------------------------------------------------------------------------
def check_party(db: Session, kind: str, pid: str) -> None:
    if kind == "user":
        u = db.get(User, pid)
        if u is None or u.status in ("banned", "deleted"):
            raise NotFound("party not found")
    elif kind == "group":
        if db.get(Group, pid) is None:
            raise NotFound("party not found")
    else:
        raise BadRequest("party kind must be user or group")


def actors(db: Session, kind: str, pid: str) -> list[str]:
    """Humans who may act for a party: the user, or the group's human admins."""
    if kind == "user":
        return [pid]
    return [u for u in member_ids(db, pid, humans_only=True) if (m := membership(db, pid, u)) and m.role == "admin"]


def can_view(db: Session, kind: str, pid: str, user_id: str) -> bool:
    return user_id == pid if kind == "user" else membership(db, pid, user_id) is not None


def acting_side(db: Session, s: RefereeSession, user_id: str) -> str:
    for side, kind, pid in (("a", s.a_kind, s.a_id), ("b", s.b_kind, s.b_id)):
        if user_id in actors(db, kind, pid):
            return side
    if viewing_side(db, s, user_id):
        raise Forbidden("only the user or a group admin can act for a party")
    raise NotFound("session not found")


def viewing_side(db: Session, s: RefereeSession, user_id: str) -> str | None:
    if can_view(db, s.a_kind, s.a_id, user_id):
        return "a"
    if can_view(db, s.b_kind, s.b_id, user_id):
        return "b"
    return None


def require_human_user(db: Session, user_id: str) -> None:
    u = db.get(User, user_id)
    if u is None or u.is_agent:
        raise Forbidden("AI agents cannot do this; a human must approve")


def get_session(db: Session, session_id: str) -> RefereeSession:
    s = db.get(RefereeSession, session_id)
    if s is None:
        raise NotFound("session not found")
    return s


def _screen_or_400(texts: list[str]) -> list[dict]:
    questions, problems = screen_questions(texts)
    if problems:
        raise HTTPException(status_code=400, detail={"error": "questions rejected",
                                                     "problems": {str(k): v for k, v in problems.items()}})
    return questions


def _check_cooldown(db: Session, a_id: str, b_id: str) -> None:
    since = utcnow() - timedelta(days=cooldown_days())
    rows = db.execute(select(RefereeSession).where(RefereeSession.status == "done",
                                                   RefereeSession.origin == "direct")).scalars()
    for r in rows:
        if {r.a_id, r.b_id} == {a_id, b_id} and r.ran_at and aware(r.ran_at) >= since:  # type: ignore[operator]
            raise HTTPException(status_code=429, detail="cool-down: this pair already ran a referee check recently")


# ---- lifecycle ------------------------------------------------------------------------------------------
def propose(db: Session, proposer_id: str, a_kind: str, a_id: str, b_kind: str, b_id: str, questions: list[str],
            purpose: str = "") -> RefereeSession:
    require_human_user(db, proposer_id)
    check_party(db, a_kind, a_id)
    check_party(db, b_kind, b_id)
    if proposer_id not in actors(db, a_kind, a_id):
        raise Forbidden("you can only propose for yourself or a group you administer")
    b_actors = actors(db, b_kind, b_id)
    if a_id == b_id or proposer_id in b_actors:
        raise BadRequest("the two parties must be different and you cannot act for both")
    try:
        from agora.modules.moderation import api as mod_api

        if any(mod_api.is_blocked(db, proposer_id, u) for u in b_actors + ([b_id] if b_kind == "user" else [])):
            raise NotFound("party not found")
        if not mod_api.allow_action(db, proposer_id, "referee.propose", 10, 86400):
            raise HTTPException(status_code=429, detail="too many referee proposals today")
    except ImportError:  # pragma: no cover
        pass
    qs = _screen_or_400(questions)
    _check_cooldown(db, a_id, b_id)
    s = RefereeSession(a_kind=a_kind, a_id=a_id, b_kind=b_kind, b_id=b_id, proposed_by=proposer_id,
                       purpose=purpose[:1000], questions=qs, approvals={"a": proposer_id})
    db.add(s)
    db.flush()
    audit(db, s.id, proposer_id, "proposed", {"version": 1, "questions": len(qs)})
    for u in b_actors:
        notify(db, u, "referee.proposed", "Someone proposes a Forgetful Referee check", "", {"session_id": s.id})
    events.publish(db, "referee.proposed", {"session_id": s.id})
    return s


def _secrets(db: Session, s: RefereeSession) -> list[RefereeSecret]:
    return list(db.execute(select(RefereeSecret).where(RefereeSecret.session_id == s.id)).scalars())


def edit_questions(db: Session, session_id: str, user_id: str, questions: list[str]) -> RefereeSession:
    s = get_session(db, session_id)
    side = acting_side(db, s, user_id)
    if s.status not in ("proposed", "approved") or _secrets(db, s):
        raise Conflict("questions can only change before any secret is submitted")
    s.questions = _screen_or_400(questions)
    s.version += 1
    s.approvals = {side: user_id}  # any edit resets approvals; the editor approves their own version
    s.status = "proposed"
    keys.destroy_session_key(s)  # an approved-then-edited session had a key; it is never used now
    s.key_ref = None
    audit(db, s.id, user_id, "edited", {"version": s.version})
    db.flush()
    return s


def approve(db: Session, session_id: str, user_id: str, version: int) -> RefereeSession:
    s = get_session(db, session_id)
    side = acting_side(db, s, user_id)
    require_human_user(db, user_id)
    if s.status != "proposed":
        raise Conflict(f"session is {s.status}")
    if version != s.version:
        raise Conflict("the question list changed; review the current version")
    s.approvals = {**(s.approvals or {}), side: user_id}
    audit(db, s.id, user_id, "approved", {"version": s.version, "side": side})
    if {"a", "b"} <= set(s.approvals):
        s.status = "approved"
        keys.new_session_key(s)
        audit(db, s.id, "system", "agreed", {"version": s.version})
    db.flush()
    return s


def store_secret(db: Session, s: RefereeSession, side: str, user_id: str, content: str) -> RefereeSecret:
    if not content or len(content) > MAX_SECRET_CHARS:
        raise BadRequest(f"secret must be 1..{MAX_SECRET_CHARS} characters")
    raw = content.encode()
    sha = hashlib.sha256(raw).hexdigest()
    seal_id = None
    try:
        from agora.modules.seal import api as seal_api

        seal_id = seal_api.seal_hash(db, user_id, sha, "referee.secret", {"session_id": s.id, "side": side})["seal_id"]
    except ImportError:  # pragma: no cover
        pass
    ct, nonce, wrapped = keys.encrypt(s, side, raw)
    sec = RefereeSecret(session_id=s.id, side=side, submitted_by=user_id, sha256=sha, seal_id=seal_id,
                        ciphertext=ct, nonce=nonce, wrapped_dek=wrapped)
    db.add(sec)
    db.flush()
    return sec


def submit_secret(db: Session, session_id: str, user_id: str, content: str) -> RefereeSession:
    s = get_session(db, session_id)
    side = acting_side(db, s, user_id)
    require_human_user(db, user_id)
    if s.status != "approved":
        raise Conflict(f"session is {s.status}")
    if any(x.side == side for x in _secrets(db, s)):
        raise Conflict("your side already submitted")
    store_secret(db, s, side, user_id, content)
    audit(db, s.id, user_id, "secret_submitted", {"side": side})
    if {x.side for x in _secrets(db, s)} == {"a", "b"}:
        run(db, s)
    return s


def _run_params(runner: object) -> set[str]:
    try:
        return set(inspect.signature(runner.run).parameters)  # type: ignore[attr-defined]
    except (TypeError, ValueError, AttributeError):
        return set()


def _takes_db(runner: object) -> bool:
    """LLM runners take `db` (the gateway applies budget, rate limit and the "agents" switch)."""
    return "db" in _run_params(runner)


def run(db: Session, s: RefereeSession) -> RefereeSession:
    """One run per approved session: decrypt, ask the sealed runner, validate strictly, deliver, erase."""
    if s.status != "approved" or s.ran_at is not None:
        raise Conflict("this session already ran or is not approved")
    refuse_if_paused(db, "execution")  # before anything runs or is erased: the caller's transaction rolls back
    secrets = {x.side: x for x in _secrets(db, s)}
    ids = [q["id"] for q in s.questions]
    runner = get_runner()
    takes_db = _takes_db(runner)
    if takes_db:  # LLM runner: the gateway's "agents" switch, checked before anything is consumed or erased
        from agora.modules.agents import gateway

        gateway.require_not_paused(db)
    s.ran_at = utcnow()
    try:
        a, b = keys.decrypt(s, secrets["a"]), keys.decrypt(s, secrets["b"])
        # with a session the LLM gateway also applies the system budget, rate limit and kill switch
        # Ground runners take `session` (the Ground's "execution" switch check reuses this transaction)
        if takes_db:
            result = runner.run(s.questions, a, b, db=db)
        elif "session" in _run_params(runner):
            result = runner.run(s.questions, a, b, session=db)
        else:
            result = runner.run(s.questions, a, b)
        answers = validate_output(result.raw, ids)
        s.attested = result.attested
        s.runner = result.runner
    except Exception:  # noqa: BLE001 - a runner failure must still erase
        answers, s.runner = None, getattr(runner, "name", "unknown")
    s.output_valid = answers is not None
    s.answers = answers or {qid: "cannot_say" for qid in ids}
    s.status = "done"
    audit(db, s.id, "system", "ran", {"runner": s.runner, "valid": s.output_valid})
    erase(db, s, "after_run")
    # delivered to both sides in the same transaction
    for kind, pid in ((s.a_kind, s.a_id), (s.b_kind, s.b_id)):
        for u in actors(db, kind, pid):
            notify(db, u, "referee.answered", "The Forgetful Referee answered", "", {"session_id": s.id})
    events.publish(db, "referee.answered", {"session_id": s.id, "origin": s.origin, "origin_ref": s.origin_ref})
    db.flush()
    return s


def erase(db: Session, s: RefereeSession, reason: str) -> None:
    """Destroy the session's key in the KeyService (cryptographic erasure: backed-up copies of the ciphertext
    become unreadable), delete ciphertexts and wrapped keys, and write a sealed erasure record (hashes only).
    If the key service is unreachable the columns are still cleared and the key destruction is retried by the
    `referee.destroy_pending_keys` job; the record says so (`key_destroyed: false`)."""
    secrets = _secrets(db, s)
    for x in secrets:
        x.ciphertext = None
        x.nonce = None
        x.wrapped_dek = None
    key_gone = keys.destroy_session_key(s)
    now = utcnow()
    s.erased_at = now
    record = {"type": "referee.erasure/v2", "session_id": s.id, "reason": reason, "at": now.isoformat(),
              "runner": s.runner, "attested": s.attested, "question_version": s.version,
              "secret_sha256": {x.side: x.sha256 for x in secrets}, "transcript_kept": False,
              "key_service": _key_service_name(), "key_destroyed": key_gone if s.key_ref else None}
    try:
        from agora.modules.seal import api as seal_api

        payload = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
        s.erasure_seal_id = seal_api.seal_payload(db, s.proposed_by, payload, "referee.erasure",
                                                  meta={"record": record})["seal_id"]
    except ImportError:  # pragma: no cover
        pass
    audit(db, s.id, "system", "erased", {"reason": reason, "seal_id": s.erasure_seal_id, "key_destroyed": key_gone})
    db.flush()


def _key_service_name() -> str:
    from agora.core.crypto import get_key_service

    try:
        return get_key_service().name
    except Exception:  # noqa: BLE001 - only a label in the record
        return "unavailable"


def refuse_if_paused(db: Session, name: str) -> None:
    """Operator kill switch (tripwire module, built in parallel; missing module = switch off)."""
    try:
        from agora.modules.tripwire import api as tw
    except ImportError:
        return
    if tw.switch_on(db, name):
        raise HTTPException(status_code=503, detail="paused by operator")


def cancel(db: Session, session_id: str, user_id: str) -> RefereeSession:
    s = get_session(db, session_id)
    acting_side(db, s, user_id)
    if s.status not in ("proposed", "approved"):
        raise Conflict(f"session is {s.status}")
    s.status = "cancelled"
    audit(db, s.id, user_id, "cancelled")
    erase(db, s, "cancelled")
    return s


def to_dict(db: Session, s: RefereeSession, viewer_side: str | None) -> dict:
    secrets = {x.side: x for x in _secrets(db, s)}
    out = {
        "session_id": s.id, "status": s.status, "origin": s.origin, "origin_ref": s.origin_ref,
        "party_a": {"kind": s.a_kind, "id": s.a_id}, "party_b": {"kind": s.b_kind, "id": s.b_id},
        "proposed_by": s.proposed_by, "purpose": s.purpose, "questions": s.questions, "version": s.version,
        "approved_by_sides": sorted((s.approvals or {}).keys()), "secrets_submitted": sorted(secrets.keys()),
        "answers": s.answers if s.status == "done" else None, "output_valid": s.output_valid,
        "runner": s.runner, "attested": s.attested, "ran_at": iso(s.ran_at), "erased_at": iso(s.erased_at),
        "erasure_seal_id": s.erasure_seal_id,
    }
    if viewer_side and viewer_side in secrets:
        out["my_secret"] = {"sha256": secrets[viewer_side].sha256, "seal_id": secrets[viewer_side].seal_id}
    return out
