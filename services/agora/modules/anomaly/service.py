"""Anomaly Drawer logic. The server sees the descriptor in `server` mode (it embeds it). In `hash_only` mode the
client submits only the vector, tags and sha256. Similarity scores are never stored or returned."""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from agora.core import embeddings, events
from agora.core.db import cosine
from agora.core.groups import groups_of, is_member
from agora.core.ids import utcnow
from agora.core.notify import notify

from .models import AnomalyEntry, AnomalyMatch

DESCRIPTOR = ("system", "method", "conditions", "expected", "observed", "magnitude", "direction")
REQUIRED = ("system", "method", "observed")
MIN_FIELDS = 5  # of 7 descriptor fields must be filled (minimum completeness)
MIN_WORDS = 15
MAX_ENTRIES_PER_DAY = 10
COOLDOWN_DAYS = 7
MATCH_TTL_DAYS = 60
MIN_TAGS = 3
_WS = re.compile(r"\s+")


def threshold() -> float:
    return float(os.environ.get("AGORA_ANOMALY_THRESHOLD", "0.8"))


def aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=utcnow().tzinfo)


def normalise(d: dict) -> str:
    """Normalised descriptor text: fixed field order, lowercase, collapsed whitespace."""
    parts = [f"{k}: {_WS.sub(' ', str(d.get(k) or '')).strip().lower()}" for k in DESCRIPTOR if d.get(k)]
    return "; ".join(parts)


def _lazy(mod: str):
    try:
        return __import__(f"agora.modules.{mod}", fromlist=["api"]).api
    except Exception:  # noqa: BLE001
        return None


def create(db: Session, user_id: str, data: dict) -> AnomalyEntry:
    day_ago = utcnow() - timedelta(days=1)
    recent = db.execute(select(AnomalyEntry.id).where(AnomalyEntry.creator_id == user_id, AnomalyEntry.created_at > day_ago)).all()
    if len(recent) >= MAX_ENTRIES_PER_DAY:
        raise HTTPException(status_code=429, detail="too many entries today")
    group_id = data.get("group_id")
    if group_id and not is_member(db, group_id, user_id):
        raise HTTPException(status_code=403, detail="not a member of this group")
    mode = data.get("mode", "server")
    emb = embeddings.get_embedder()
    if mode == "hash_only":
        vec, tags, sha = data.get("vector"), [str(t).lower()[:40] for t in data.get("tags") or []], (data.get("sha256") or "").lower()
        if not vec or len(vec) != emb.dim or not re.fullmatch(r"[0-9a-f]{64}", sha) or len(set(tags)) < MIN_TAGS:
            raise ValueError(f"hash_only needs a {emb.dim}-d vector from the shared embedding model, sha256 and >= {MIN_TAGS} tags")
        fields: dict = {}
    else:
        fields = {k: (data.get(k) or "").strip() for k in DESCRIPTOR}
        missing = [k for k in REQUIRED if not fields[k]]
        if missing or sum(1 for k in DESCRIPTOR if fields[k]) < MIN_FIELDS or len(normalise(fields).split()) < MIN_WORDS:
            raise ValueError(f"descriptor too thin: fill {', '.join(REQUIRED)} and at least {MIN_FIELDS} of {len(DESCRIPTOR)} fields "
                             f"(about {MIN_WORDS} words)")
        vec, tags = emb.embed([normalise(fields)])[0], []
        canon = json.dumps({**fields, "free_text": data.get("free_text") or "", "creator": user_id}, sort_keys=True)
        sha = hashlib.sha256(canon.encode()).hexdigest()
    entry = AnomalyEntry(creator_id=user_id, group_id=group_id, mode=mode, free_text=data.get("free_text"), tags=tags,
                         vector=vec, sha256=sha, **{k: v or None for k, v in fields.items()})
    db.add(entry)
    db.flush()
    seal = _lazy("seal")
    if seal:
        try:
            entry.seal_id = seal.seal_hash(db, user_id, sha, "anomaly_entry", {"anomaly_entry_id": entry.id})["seal_id"]
        except Exception:  # noqa: BLE001
            entry.seal_id = None
    db.flush()
    match_entry(db, entry)
    return entry


def can_view(db: Session, entry: AnomalyEntry, user_id: str) -> bool:
    return entry.creator_id == user_id or bool(entry.group_id and is_member(db, entry.group_id, user_id))


def entry_dict(db: Session, e: AnomalyEntry) -> dict:
    d = {"id": e.id, "group_id": e.group_id, "mode": e.mode, "created_at": e.created_at.isoformat(), "status": e.status,
         "sha256": e.sha256, "seal_id": e.seal_id, "tags": e.tags, "free_text": e.free_text,
         **{k: getattr(e, k) for k in DESCRIPTOR}, "timestamp": None}
    seal = _lazy("seal")
    if seal and e.seal_id:
        s = seal.get_seal(db, e.seal_id)
        d["timestamp"] = s["timestamp"] if s else None
    return d


def delete(db: Session, e: AnomalyEntry) -> None:
    """Content removed; the seal (bare hash) remains as evidence of priority."""
    e.status = "deleted"
    for k in (*DESCRIPTOR, "free_text"):
        setattr(e, k, None)
    e.vector, e.tags = None, []
    for m in db.execute(select(AnomalyMatch).where(or_(AnomalyMatch.entry_a == e.id, AnomalyMatch.entry_b == e.id),
                                                    AnomalyMatch.status == "pending")).scalars():
        m.status, m.closed_at = "closed", utcnow()
    db.flush()


# ---- matching ---------------------------------------------------------------------------------------------

def independent(db: Session, a: AnomalyEntry, b: AnomalyEntry) -> bool:
    """Different owners, no shared group, not connected, no co-authorship, not blocked. Fails closed."""
    ua, ub = a.creator_id, b.creator_id
    if ua == ub or (a.group_id and a.group_id == b.group_id):
        return False
    if {g.id for g in groups_of(db, ua)} & {g.id for g in groups_of(db, ub)}:
        return False
    for g_a, other in ((a.group_id, ub), (b.group_id, ua)):
        if g_a and is_member(db, g_a, other):
            return False
    req, intg, mod = _lazy("requests"), _lazy("integrations"), _lazy("moderation")
    if req is None or req.are_connected(db, ua, ub) or req.has_pending(db, ua, ub):
        return False
    if intg is not None and intg.coauthor_keys(db, ua) & intg.coauthor_keys(db, ub):
        return False
    return not (mod is not None and mod.is_blocked(db, ua, ub))


def _similar(a: AnomalyEntry, b: AnomalyEntry) -> bool:
    if not a.vector or not b.vector or len(a.vector) != len(b.vector):
        return False
    if "hash_only" in (a.mode, b.mode) and a.tags and b.tags and not ({*a.tags} & {*b.tags}):
        return False
    return cosine(a.vector, b.vector) >= threshold()


def _cooling(db: Session, user_id: str, now: datetime) -> bool:
    cutoff = now - timedelta(days=COOLDOWN_DAYS)
    rows = db.execute(select(AnomalyMatch.created_at).where(or_(AnomalyMatch.user_a == user_id, AnomalyMatch.user_b == user_id))).all()
    return any(aware(r[0]) > cutoff for r in rows)


def _pair_exists(db: Session, a: str, b: str) -> bool:
    return db.execute(select(AnomalyMatch.id).where(or_((AnomalyMatch.entry_a == a) & (AnomalyMatch.entry_b == b),
                                                        (AnomalyMatch.entry_a == b) & (AnomalyMatch.entry_b == a)))).first() is not None


def match_entry(db: Session, entry: AnomalyEntry, now: datetime | None = None) -> int:
    """Look for independent entries similar to `entry`; each owner is told only that a similar anomaly was logged."""
    now = now or utcnow()
    if entry.status != "active" or _cooling(db, entry.creator_id, now):
        return 0
    others = db.execute(select(AnomalyEntry).where(AnomalyEntry.status == "active", AnomalyEntry.creator_id != entry.creator_id,
                                                   AnomalyEntry.vector.is_not(None))).scalars().all()
    made = 0
    for o in others:
        if made or not _similar(entry, o) or _pair_exists(db, entry.id, o.id) or _cooling(db, o.creator_id, now):
            continue
        if not independent(db, entry, o):
            continue
        m = AnomalyMatch(entry_a=entry.id, entry_b=o.id, user_a=entry.creator_id, user_b=o.creator_id)
        db.add(m)
        db.flush()
        for uid, eid in ((m.user_a, m.entry_a), (m.user_b, m.entry_b)):
            notify(db, uid, "anomaly.match", "Someone else has logged a similar anomaly",
                   "No details or identity are shared. You can choose whether to be introduced.",
                   {"match_id": m.id, "entry_id": eid})
        events.publish(db, "anomaly.matched", {"match_id": m.id})  # no entry content, no user ids
        made += 1
    return made


def find_matches(db: Session, now: datetime | None = None) -> int:
    """Periodic job: expire old matches, then try every active entry. Returns the number of new matches."""
    now = now or utcnow()
    for m in db.execute(select(AnomalyMatch).where(AnomalyMatch.status == "pending")).scalars():
        if aware(m.created_at) < now - timedelta(days=MATCH_TTL_DAYS):
            m.status, m.closed_at = "closed", now
    total = 0
    for e in db.execute(select(AnomalyEntry).where(AnomalyEntry.status == "active")).scalars().all():
        total += match_entry(db, e, now)
    db.flush()
    return total


# ---- consent ----------------------------------------------------------------------------------------------

def _public_seal(s: dict | None) -> dict | None:
    """Seal proof without owner_id or entry meta (those would link the persona to the account)."""
    return None if not s else {k: s.get(k) for k in ("sha256", "created_at", "timestamp")}


def match_dict(db: Session, m: AnomalyMatch, viewer: str) -> dict:
    mine_a = m.user_a == viewer
    other = m.user_b if mine_a else m.user_a
    d = {"match_id": m.id, "my_entry_id": m.entry_a if mine_a else m.entry_b, "my_consent": m.consent_a if mine_a else m.consent_b,
         "status": "closed" if m.status == "closed" else ("introduced" if m.status == "introduced" else "pending"),
         "message": "Someone else has logged a similar anomaly."}
    if m.status == "introduced":
        persona = None
        prof = _lazy("profile")
        if prof:
            persona = prof.persona_for(db, other)
        seal = _lazy("seal")
        their_seal = db.get(AnomalyEntry, m.entry_b if mine_a else m.entry_a)
        d["introduction"] = {
            "handle": m.handle, "persona": persona,
            "their_seal": _public_seal(seal.get_seal(db, their_seal.seal_id)) if seal and their_seal and their_seal.seal_id else None,
            "note": "Nothing has been sent. POST /v1/anomaly/matches/{match_id}/connect-data to get the connect-request data.",
        }
    return d


def connect_data(m: AnomalyMatch, viewer: str) -> dict:
    """The one deliberate identity reveal: only after both consented, only to the two parties."""
    if m.status != "introduced" or not (m.consent_a and m.consent_b):
        raise LookupError("not introduced")
    other = m.user_b if m.user_a == viewer else m.user_a
    return {"connect_request": {"to_user_id": other, "message": "We both logged a similar unexplained result in the Anomaly Drawer."}}


def consent(db: Session, m: AnomalyMatch, user_id: str, agree: bool) -> AnomalyMatch:
    if m.status == "closed":
        raise LookupError("match closed")
    if user_id == m.user_a:
        m.consent_a = agree
    else:
        m.consent_b = agree
    if m.consent_a and m.consent_b:  # a decline stays invisible to the other side; the match just expires
        m.status = "introduced"
        events.publish(db, "anomaly.introduced", {"match_id": m.id})
    db.flush()
    return m
