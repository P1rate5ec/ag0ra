"""Build and store a person's research fingerprint from their profile and imported works."""
from __future__ import annotations

from collections import Counter

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.embeddings import embed_one, tokenize
from agora.core.models import User

from . import deps
from .models import Fingerprint

MAX_WORKS = 30
MAX_KEYWORDS = 20


def norm(label: str) -> str:
    return " ".join(str(label).lower().split())


def _norm_list(values) -> list[str]:
    out: list[str] = []
    for v in values or []:
        n = norm(v)
        if n and n not in out:
            out.append(n)
    return out


def _profile_fallback_text(profile: dict) -> str:
    parts = [profile.get("bio") or ""]
    for key in ("fields", "methods", "topics", "open_questions"):
        val = profile.get(key) or []
        parts.append(" ".join(val) if isinstance(val, list) else str(val))
    return " ".join(p for p in parts if p)


def get_fingerprint(db: Session, user_id: str) -> Fingerprint | None:
    return db.execute(select(Fingerprint).where(Fingerprint.user_id == user_id)).scalar_one_or_none()


def refresh(db: Session, user_id: str) -> Fingerprint | None:
    """Rebuild the fingerprint. Returns None (and removes any old one) for unknown, inactive or agent users."""
    user = db.get(User, user_id)
    fp = get_fingerprint(db, user_id)
    if user is None or user.status != "active" or user.is_agent:
        if fp is not None:
            db.delete(fp)
            db.flush()
        return None

    profile = deps.get_profile(db, user_id) or {}
    text = deps.profile_text(db, user_id) or _profile_fallback_text(profile)
    works = deps.works_for(db, user_id)[:MAX_WORKS]

    fields = _norm_list(profile.get("fields"))
    topics = _norm_list(profile.get("topics"))
    coauthors: set[str] = set()
    work_texts: list[str] = []
    for w in works:
        work_texts.append(f"{w.get('title') or ''}. {w.get('abstract') or ''}")
        for t in w.get("topics") or []:
            if isinstance(t, dict):
                if t.get("field") and norm(t["field"]) not in fields:
                    fields.append(norm(t["field"]))
                if t.get("name") and norm(t["name"]) not in topics:
                    topics.append(norm(t["name"]))
        coauthors |= {str(k) for k in (w.get("coauthor_keys") or [])}

    methods = _norm_list(profile.get("methods"))
    oq = profile.get("open_questions") or []
    needs = sorted(set(tokenize(" ".join(oq) if isinstance(oq, list) else str(oq))))
    # profile_text already leaves out fields the person marked private; raw labels below are used only for
    # hard rules and (visibility-filtered) explanations, never embedded on their own.
    full_text = " ".join([text, *work_texts]).strip()
    keywords = [k for k, _ in Counter(tokenize(full_text)).most_common(MAX_KEYWORDS)]

    if fp is None:
        fp = Fingerprint(user_id=user_id)
        db.add(fp)
    fp.vector = embed_one(full_text) if full_text else None
    fp.fields = fields
    fp.methods = methods
    fp.topics = topics
    fp.keywords = keywords
    fp.coauthors = sorted(coauthors)
    fp.needs = needs
    fp.goals = _norm_list(profile.get("goals"))
    fp.languages = _norm_list(profile.get("languages"))
    fp.career_stage = norm(profile.get("career_stage") or "")
    fp.n_works = len(works)
    db.flush()
    events.publish(db, "matching.fingerprint_updated", {"user_id": user_id})
    return fp


def delete_for(db: Session, user_id: str) -> None:
    fp = get_fingerprint(db, user_id)
    if fp is not None:
        db.delete(fp)
        db.flush()
