"""The Folklore File logic.

Blindness rules: reviewers never see the count or the submitter; the submitter sees only a status; members see a
confirmation band, never who. Status changes happen only in the batch `run_maintenance` (not on each vote), so the
moment an entry turns visible cannot be tied to one reviewer's vote.
"""
from __future__ import annotations

import logging
import os
import re
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.ids import utcnow
from agora.core.models import GroupMember, User
from agora.core.notify import notify

from .models import FolkloreReport, Review, Statement

log = logging.getLogger("agora.folklore")

SCOPE_KINDS = ("field", "method", "instrument", "process", "venue", "funder", "organisation")
MAX_DISPUTE_RATIO = 0.34
TTL_DAYS = 365
REPORTS_TO_HIDE = 3
MAX_REVIEWERS = 40
NOT_FOUND = "not found"
NAMED_PERSON = ("Statements must be about a method, instrument, process or organisation-level practice, "
                "not about named individuals. Please rephrase without names.")

_HONORIFIC = re.compile(r"\b(Dr|Prof|Professor|Mr|Mrs|Ms|Mx|Sir|Dame)\.?\s+[A-Z]")
_HANDLE = re.compile(r"(?<![\w@])@[A-Za-z0-9_.]{2,}")
_POSSESSIVE = re.compile(r"\b[A-Z][a-z]+'s\s+(lab|group|team|student|postdoc|paper)\b")
_CAP_PAIR = re.compile(r"\b([A-Z][a-z]+)\s+([A-Z][a-z]+)\b")
_ORG_WORDS = {
    "the", "a", "an", "in", "on", "at", "our", "my", "most", "many", "all", "if", "when", "for", "every", "any",
    "university", "institute", "lab", "laboratory", "society", "foundation", "council", "agency", "journal",
    "national", "research", "science", "health", "medical", "center", "centre", "college", "school", "office",
    "european", "american", "canadian", "british", "royal", "federal", "department", "ministry", "trust", "fund",
}


def flag_enabled() -> bool:
    return os.environ.get("AGORA_FLAG_FOLKLORE", "0") == "1"


def min_confirmations() -> int:
    try:
        return max(3, int(os.environ.get("AGORA_FOLKLORE_K", "5")))
    except ValueError:
        return 5


def band(n: int) -> str:
    if n >= 25:
        return "25+"
    if n >= 10:
        return "10-24"
    return f"{min_confirmations()}-9"


def _aware(dt):
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=utcnow().tzinfo)


# ---------------------------------------------------------------- checks
def names_individual(text: str) -> bool:
    if _HONORIFIC.search(text) or _HANDLE.search(text) or _POSSESSIVE.search(text):
        return True
    for a, b in _CAP_PAIR.findall(text):
        if a.lower() not in _ORG_WORDS and b.lower() not in _ORG_WORDS:
            return True
    return False


def _moderation_ok(text: str) -> bool:
    try:
        from agora.modules.moderation import api as mod_api

        return mod_api.check_text(text)[0]
    except Exception:  # noqa: BLE001
        return True


def _tokens(s: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", s.lower()) if len(t) > 1}


def insider_corpus(db: Session, user_id: str) -> str:
    """Verified evidence only: imported works (titles, topics) and shown persona badges. Not self-declared profile."""
    parts: list[str] = []
    try:
        from agora.modules.integrations import api as integ

        for w in integ.works_for(db, user_id):
            parts.append(w.get("title") or "")
            parts.extend(f"{t.get('name', '')} {t.get('field', '')}" for t in (w.get("topics") or []))
    except Exception:  # noqa: BLE001
        log.debug("folklore: optional module call failed")
    try:
        from agora.modules.profile import api as profile_api

        p = profile_api.persona_for(db, user_id)
        parts.extend((p or {}).get("badges") or [])
    except Exception:  # noqa: BLE001
        log.debug("folklore: optional module call failed")
    return " ".join(parts)


def is_insider(db: Session, user_id: str, scope_name: str) -> bool:
    need = _tokens(scope_name)
    return bool(need) and need <= _tokens(insider_corpus(db, user_id))


def _groups(db: Session, user_id: str) -> set[str]:
    rows = db.execute(select(GroupMember.group_id).where(GroupMember.user_id == user_id, GroupMember.left_at.is_(None)))
    return set(rows.scalars())


def _keys_and_dois(db: Session, user_id: str) -> tuple[set[str], set[str]]:
    try:
        from agora.modules.integrations import api as integ

        works = integ.works_for(db, user_id)
    except Exception:  # noqa: BLE001
        return set(), set()
    keys = {k.lower().replace("https://orcid.org/", "") for w in works for k in (w.get("coauthor_keys") or [])}
    return keys, {w["doi"] for w in works if w.get("doi")}


def tied(db: Session, a: str, b: str, cache: dict | None = None) -> bool:
    """Same group (current) or co-authors (shared DOI, or one's ORCID in the other's co-author keys)."""
    cache = cache if cache is not None else {}

    def info(uid: str):
        if uid not in cache:
            u = db.get(User, uid)
            keys, dois = _keys_and_dois(db, uid)
            cache[uid] = (_groups(db, uid), keys, dois, (u.orcid or "").lower() if u else "")
        return cache[uid]

    ga, ka, da, oa = info(a)
    gb, kb, db_, ob = info(b)
    return bool(ga & gb) or bool(da & db_) or (bool(oa) and oa in kb) or (bool(ob) and ob in ka)


def independent_count(db: Session, user_ids: list[str]) -> int:
    """Number of clusters of mutually tied confirmers (a tied cluster counts once)."""
    parent = {u: u for u in user_ids}
    cache: dict = {}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i, a in enumerate(user_ids):
        for b in user_ids[i + 1:]:
            if tied(db, a, b, cache):
                parent[find(a)] = find(b)
    return len({find(u) for u in user_ids})


# ---------------------------------------------------------------- submit and review
def _candidate_reviewers(db: Session, scope_name: str, submitter_id: str) -> list[str]:
    ids: list[str] = []
    try:
        from agora.modules.matching import api as matching_api

        ids = [r["user_id"] for r in matching_api.search_people(db, scope_name, exclude_user_ids=[submitter_id], limit=100)]
    except Exception:  # noqa: BLE001
        ids = []
    scan = db.execute(select(User.id).where(User.status == "active", User.is_agent.is_(False)).limit(2000)).scalars()
    ids = list(dict.fromkeys([*ids, *scan]))
    cache: dict = {}
    out = []
    for uid in ids:
        if uid == submitter_id or not is_insider(db, uid, scope_name) or tied(db, submitter_id, uid, cache):
            continue
        out.append(uid)
        if len(out) >= MAX_REVIEWERS:
            break
    return out


def submit(db: Session, user_id: str, scope_kind: str, scope_name: str, text: str) -> Statement:
    raw_scope = " ".join((scope_name or "").split())
    scope_name = raw_scope.lower()
    text = (text or "").strip()
    if scope_kind not in SCOPE_KINDS:
        raise BadRequest("scope_kind must be one of " + ", ".join(SCOPE_KINDS))
    if not scope_name or not 10 <= len(text) <= 1000:
        raise BadRequest("scope name and a statement of 10 to 1000 characters are required")
    if names_individual(text) or names_individual(raw_scope):
        raise BadRequest(NAMED_PERSON)
    if not _moderation_ok(text):
        raise BadRequest("statement was not accepted by the content filter; please rephrase")
    if not is_insider(db, user_id, scope_name):
        raise Forbidden("only verified insiders of this scope (by imported works or badges) can submit")
    try:
        from agora.modules.moderation import api as mod_api

        if not mod_api.allow_action(db, user_id, "folklore.submit", 5, 86400):
            raise Conflict("too many statements today")
    except ImportError:
        pass
    st = Statement(scope_kind=scope_kind, scope_name=scope_name, text=text, submitter_id=user_id)
    db.add(st)
    db.flush()
    for uid in _candidate_reviewers(db, scope_name, user_id):
        rv = Review(statement_id=st.id, reviewer_id=uid)
        db.add(rv)
        db.flush()
        notify(db, uid, "folklore.review", "Insiders of your field asked: is this true?", "", {"review_id": rv.id})
    return st


def pending_reviews(db: Session, user_id: str) -> list[dict[str, Any]]:
    rows = db.execute(select(Review).where(Review.reviewer_id == user_id)).scalars().all()
    out = []
    for rv in rows:
        st = db.get(Statement, rv.statement_id)
        if st is None or st.status in ("taken_down", "withdrawn", "hidden"):
            continue
        fresh = rv.voted_at is not None and _aware(rv.voted_at) >= utcnow() - timedelta(days=TTL_DAYS)
        if rv.vote == "asked" or not fresh:
            out.append({"review_id": rv.id, "scope": {"kind": st.scope_kind, "name": st.scope_name}, "text": st.text,
                        "reconfirm": rv.vote != "asked"})
    return out


def vote(db: Session, user_id: str, review_id: str, choice: str) -> None:
    rv = db.get(Review, review_id)
    st = db.get(Statement, rv.statement_id) if rv is not None else None
    if rv is None or st is None or rv.reviewer_id != user_id or st.status in ("taken_down", "withdrawn", "hidden"):
        raise NotFound(NOT_FOUND)
    if choice not in ("confirm", "dispute", "abstain"):
        raise BadRequest("vote must be confirm, dispute or abstain")
    rv.vote, rv.voted_at = choice, utcnow()
    db.flush()


# ---------------------------------------------------------------- batch status, decay
def evaluate(db: Session, st: Statement) -> str:
    cutoff = utcnow() - timedelta(days=TTL_DAYS)
    rows = db.execute(select(Review).where(Review.statement_id == st.id)).scalars().all()
    fresh = [r for r in rows if r.voted_at is not None and _aware(r.voted_at) >= cutoff]
    confirmers = [r.reviewer_id for r in fresh if r.vote == "confirm"]
    disputes = sum(1 for r in fresh if r.vote == "dispute")
    n = independent_count(db, confirmers) if confirmers else 0
    st.confirm_count = n
    ok = n >= min_confirmations() and disputes / max(1, len(confirmers) + disputes) < MAX_DISPUTE_RATIO
    if ok:
        st.last_confirmed_at = max(_aware(r.voted_at) for r in fresh if r.vote == "confirm")
        return "visible"
    return "stale" if st.status in ("visible", "stale") else "pending"


def run_maintenance(db: Session) -> dict[str, int]:
    changed = 0
    rows = db.execute(select(Statement).where(Statement.status.in_(("pending", "visible", "stale")))).scalars().all()
    for st in rows:
        new = evaluate(db, st)
        if new != st.status:
            if new == "stale":
                for rv in db.execute(select(Review).where(Review.statement_id == st.id, Review.vote == "confirm")).scalars():
                    notify(db, rv.reviewer_id, "folklore.reconfirm", "Is this still true in your field?", "", {"review_id": rv.id})
            st.status = new
            changed += 1
    db.flush()
    return {"checked": len(rows), "changed": changed}


# ---------------------------------------------------------------- reading, reports, takedown
def entry_view(st: Statement) -> dict[str, Any]:
    return {"id": st.id, "scope": {"kind": st.scope_kind, "name": st.scope_name}, "scope_kind": st.scope_kind,
            "scope_name": st.scope_name, "text": st.text, "confirmations": band(st.confirm_count),
            "last_confirmed": st.last_confirmed_at.strftime("%Y-%m") if st.last_confirmed_at else None}


def entries(db: Session, scope_kind: str = "", scope_name: str = "") -> list[dict[str, Any]]:
    stmt = select(Statement).where(Statement.status == "visible")
    if scope_kind:
        stmt = stmt.where(Statement.scope_kind == scope_kind)
    if scope_name:
        stmt = stmt.where(Statement.scope_name == " ".join(scope_name.lower().split()))
    return [entry_view(s) for s in db.execute(stmt.order_by(Statement.scope_name).limit(200)).scalars()]


def mine(db: Session, user_id: str) -> list[dict[str, Any]]:
    rows = db.execute(select(Statement).where(Statement.submitter_id == user_id)).scalars().all()
    return [{"id": s.id, "scope": {"kind": s.scope_kind, "name": s.scope_name}, "scope_kind": s.scope_kind,
             "scope_name": s.scope_name, "text": s.text, "status": s.status,
             "confirmations": band(s.confirm_count) if s.status == "visible" else None} for s in rows]


def withdraw(db: Session, user_id: str, statement_id: str) -> None:
    st = db.get(Statement, statement_id)
    if st is None or st.submitter_id != user_id:
        raise NotFound(NOT_FOUND)
    st.status = "withdrawn"
    db.flush()


def report(db: Session, user_id: str, statement_id: str, reason: str) -> dict[str, Any]:
    st = db.get(Statement, statement_id)
    if st is None or st.status != "visible":
        raise NotFound(NOT_FOUND)
    exists = db.execute(select(FolkloreReport).where(FolkloreReport.statement_id == st.id,
                                                     FolkloreReport.reporter_id == user_id)).scalar_one_or_none()
    if exists is None:
        db.add(FolkloreReport(statement_id=st.id, reporter_id=user_id, reason=reason[:200]))
        db.flush()
        try:
            from agora.modules.moderation import api as mod_api

            mod_api.report(db, user_id, "other", f"folklore_statement:{st.id}", reason[:200] or "report")
        except Exception:  # noqa: BLE001
            log.debug("folklore: optional module call failed")
    n = len(db.execute(select(FolkloreReport.id).where(FolkloreReport.statement_id == st.id)).all())
    if n >= REPORTS_TO_HIDE:
        st.status = "hidden"  # waits for a moderator: takedown or restore
    db.flush()
    return {"reported": True}


def moderate(db: Session, statement_id: str, action: str) -> dict[str, Any]:
    st = db.get(Statement, statement_id)
    if st is None:
        raise NotFound(NOT_FOUND)
    if action == "takedown":
        st.status = "taken_down"
    elif action == "restore":
        db.execute(delete(FolkloreReport).where(FolkloreReport.statement_id == st.id))
        st.status = "pending"
        st.status = evaluate(db, st)
    else:
        raise BadRequest("action must be takedown or restore")
    db.flush()
    return {"id": st.id, "status": st.status}
