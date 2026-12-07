"""Who to ask: teammates (step 1) and verified outside experts (step 2). All other modules are optional."""
from __future__ import annotations

import logging
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import groups as core_groups
from agora.core.db import cosine
from agora.core.embeddings import embed_one
from agora.core.models import User

from .models import Escalation, Expert

log = logging.getLogger("agora.secondopinion")
_WORD = re.compile(r"[a-z0-9][a-z0-9\-]{2,}")
_STOP = {"the", "and", "for", "with", "that", "this", "from", "how", "what", "why", "does", "are", "can", "our",
         "using", "use", "into", "when", "which", "there", "their", "have", "has", "not", "but", "any", "you"}


def terms(text: str) -> set[str]:
    return {w for w in _WORD.findall((text or "").lower()) if w not in _STOP}


def teaser_for(question: str, fields: list[str] | None = None, limit: int = 6) -> str:
    """Redacted teaser for confidential questions: topic keywords only, never the question text."""
    words = sorted(terms(question), key=len, reverse=True)[:limit]
    topic = ", ".join(sorted(words)) or "general"
    extra = f" Fields: {', '.join(fields)}." if fields else ""
    return f"Confidential question about: {topic}.{extra} Claim and agree to confidentiality to read it."


def _blocked(db: Session, user_id: str) -> set[str]:
    try:
        from agora.modules.moderation import api as mod

        return set(mod.blocked_ids(db, user_id))
    except Exception:  # noqa: BLE001
        return set()


def _search_scores(db: Session, text: str, exclude: set[str]) -> dict[str, float]:
    try:
        from agora.modules.matching import api as matching

        return {r["user_id"]: float(r.get("score", 0.0)) for r in matching.search_people(db, text, exclude_user_ids=tuple(exclude), limit=200)}
    except Exception:  # noqa: BLE001
        return {}


def _active_humans(db: Session, ids: set[str]) -> set[str]:
    if not ids:
        return set()
    rows = db.execute(select(User.id).where(User.id.in_(ids), User.is_agent.is_(False), User.status == "active")).scalars()
    return set(rows)


def teammates(db: Session, esc: Escalation, limit: int = 5) -> list[dict[str, Any]]:
    """Members of the requester's group (or all their groups), ranked by fingerprint relevance to the question."""
    group_ids = [esc.group_id] if esc.group_id else [g.id for g in core_groups.groups_of(db, esc.requester_id)]
    ids: set[str] = set()
    for gid in group_ids:
        ids.update(core_groups.member_ids(db, gid, humans_only=True))
    exclude = {esc.requester_id, esc.agent_id or ""} | _blocked(db, esc.requester_id)
    ids = _active_humans(db, ids - exclude)
    scores = _search_scores(db, esc.question, exclude)
    ranked = sorted(ids, key=lambda u: (-scores.get(u, 0.0), u))[:limit]
    return [{"user_id": u, "score": round(scores.get(u, 0.0), 4), "why": {"reason": "teammate"}} for u in ranked]


def compute_evidence(db: Session, user_id: str, fields: list[str]) -> dict[str, Any]:
    """Topic-evidence summary from the expert's imported works: count and the most relevant titles per field."""
    try:
        from agora.modules.integrations import api as integ

        works = integ.works_for(db, user_id) or []
    except Exception:  # noqa: BLE001
        works = []
    per_field: dict[str, Any] = {}
    for f in fields:
        ft = terms(f)
        hits = []
        for w in works:
            topic_names = " ".join(f"{t.get('name', '')} {t.get('field', '')}" for t in (w.get("topics") or []) if isinstance(t, dict))
            wt = terms(f"{w.get('title', '')} {w.get('abstract', '') or ''} {topic_names}")
            overlap = len(ft & wt)
            if overlap:
                hits.append((overlap, w.get("year") or 0, w.get("title") or ""))
        hits.sort(reverse=True)
        per_field[f] = {"n": len(hits), "titles": [h[2] for h in hits[:3]]}
    return {"n_works": len(works), "fields": per_field}


def question_evidence(expert: Expert, works_titles_by_field: dict[str, Any], question: str) -> dict[str, Any]:
    """Relevant works for this question: fields whose terms overlap the question."""
    q = terms(question)
    relevant = 0
    titles: list[str] = []
    for f, ev in (works_titles_by_field or {}).items():
        if terms(f) & q or any(terms(t) & q for t in ev.get("titles", [])):
            relevant += int(ev.get("n", 0))
            titles.extend(ev.get("titles", []))
    return {"relevant_works": relevant, "titles": list(dict.fromkeys(titles))[:3]}


def _badges(db: Session, user_id: str) -> list[str]:
    try:
        from agora.modules.profile import api as profile

        persona = profile.persona_for(db, user_id)
        return list((persona or {}).get("badges") or [])
    except Exception:  # noqa: BLE001
        return []


def credentials(db: Session, user_id: str, question: str = "") -> dict[str, Any]:
    """The verified credentials shown with an answer: pen name/badges and paper evidence (never private data)."""
    ex = db.execute(select(Expert).where(Expert.user_id == user_id)).scalar_one_or_none()
    persona = None
    try:
        from agora.modules.profile import api as profile

        persona = profile.persona_for(db, user_id)
    except Exception:  # noqa: BLE001
        persona = None
    user = db.get(User, user_id)
    out: dict[str, Any] = {"user_id": user_id, "display_name": user.display_name if user else "",
                           "persona": persona, "badges": list((persona or {}).get("badges") or []), "is_registered_expert": ex is not None}
    if ex is not None:
        out["fields"] = list(ex.fields or [])
        out["evidence"] = question_evidence(ex, (ex.evidence or {}).get("fields", {}), question)
        out["quality"] = quality(ex)
    return out


def quality(ex: Expert) -> dict[str, Any]:
    decided = ex.accepted_count + ex.rejected_count
    return {"answers": ex.answers_count, "acceptance_rate": round(ex.accepted_count / decided, 3) if decided else None,
            "disputes": ex.disputes_count,
            "avg_response_minutes": round(ex.total_response_seconds / ex.answers_count / 60, 1) if ex.answers_count else None}


def experts(db: Session, esc: Escalation, limit: int = 5, exclude: set[str] | None = None) -> list[dict[str, Any]]:
    """Verified outside experts, ranked by relevance, verification strength, acceptance rate and response time."""
    blocked = _blocked(db, esc.requester_id)
    skip = {esc.requester_id, esc.agent_id or ""} | blocked | (exclude or set())
    bad_inst = {i.strip().lower() for i in (esc.exclude_institutions or []) if i.strip()}
    rows = db.execute(select(Expert).where(Expert.available.is_(True))).scalars().all()
    active = _active_humans(db, {r.user_id for r in rows})
    qv = embed_one(esc.question)
    search = _search_scores(db, esc.question, skip)
    out = []
    for ex in rows:
        if ex.user_id in skip or ex.user_id not in active:
            continue
        if bad_inst and (ex.institution or "").strip().lower() in bad_inst:
            continue
        if ex.price_minor > esc.max_price_minor:
            continue
        if esc.confidential and not ex.accepts_confidential:
            continue
        ev = question_evidence(ex, (ex.evidence or {}).get("fields", {}), esc.question)
        relevance = max(cosine(qv, embed_one(" ".join(ex.fields or []) + " " + " ".join(ev["titles"]))), search.get(ex.user_id, 0.0))
        verification = min(ev["relevant_works"], 10) / 10 + min(len(_badges(db, ex.user_id)), 3) * 0.05
        q = quality(ex)
        acc = q["acceptance_rate"] if q["acceptance_rate"] is not None else 0.5
        speed = 1.0 / (1.0 + (q["avg_response_minutes"] or 60) / 60)
        penalty = 0.1 * min(ex.disputes_count, 5)
        score = 0.45 * relevance + 0.3 * verification + 0.15 * acc + 0.1 * speed - penalty
        out.append({"user_id": ex.user_id, "score": round(score, 4),
                    "why": {"reason": "verified expert", "relevant_works": ev["relevant_works"], "titles": ev["titles"],
                            "price_minor": ex.price_minor}})
    out.sort(key=lambda r: (-r["score"], r["user_id"]))
    return out[:limit]
