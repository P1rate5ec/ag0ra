"""Human Hand Record: what the humans contributed to AI-assisted work, with evidence references, sealed."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.groups import is_member
from agora.core.ids import utcnow
from agora.core.models import User

from .models import HHAIUse, HHEntry, HHRecord

STATEMENT = ("This record collects what members declared about human and AI contributions, with references to "
             "timestamps and ledger entries. It is evidence only. It is not legal advice, not a patent, and not an "
             "official copyright registration. Inventorship and authorship are legal or editorial determinations "
             "made by a patent attorney, a court or a journal, not by Agora. It cannot override the rights of a "
             "university, employer or funder. It may be disclosed in legal proceedings.")
CATEGORIES = {
    "conception": "Conception of the problem or idea",
    "experimental_design": "Experimental or study design",
    "key_decision": "Key decision",
    "ai_output_selection": "Selection or rejection of AI outputs",
    "interpretation": "Interpretation of results",
    "writing_editing": "Writing and editing",
    "correction": "Correction of an AI agent",
}
EVIDENCE_TYPES = ("ledger", "seal", "vault", "chat", "ipregistry", "agents_audit", "other")
HEX64 = re.compile(r"^[0-9a-f]{64}$")


def clean_evidence(evidence: list[dict] | None) -> list[dict]:
    """References only: {type, ref, sha256?}. Anything else (e.g. message text) is dropped."""
    out = []
    for e in (evidence or [])[:50]:
        typ = str(e.get("type") or "")
        if typ not in EVIDENCE_TYPES:
            raise ValueError(f"evidence type must be one of {', '.join(EVIDENCE_TYPES)}")
        ref = str(e.get("ref") or "").strip()[:200]
        sha = str(e.get("sha256") or "").lower() or None
        if not ref and not sha:
            raise ValueError("evidence needs a ref (id) or a sha256")
        if sha and not HEX64.match(sha):
            raise ValueError("evidence sha256 must be 64 hex characters")
        out.append({"type": typ, "ref": ref, "sha256": sha})
    return out


def can_view(db: Session, r: HHRecord, user_id: str) -> bool:
    if user_id == r.created_by or (r.group_id and is_member(db, r.group_id, user_id)):
        return True
    return db.execute(select(HHEntry.id).where(HHEntry.record_id == r.id, HHEntry.user_id == user_id)).first() is not None


def can_edit(db: Session, r: HHRecord, user_id: str) -> bool:
    return user_id == r.created_by or bool(r.group_id and is_member(db, r.group_id, user_id))


def create(db: Session, user_id: str, item_id: str, title: str, group_id: str | None) -> HHRecord:
    if group_id and not is_member(db, group_id, user_id):
        raise PermissionError("you are not a member of that group")
    r = HHRecord(item_id=item_id[:64], title=title.strip()[:300], group_id=group_id, created_by=user_id)
    db.add(r)
    db.flush()
    return r


def _draft(r: HHRecord) -> None:
    if r.status != "draft":
        raise ValueError("record is sealed; start a new record for later work")


def add_entry(db: Session, r: HHRecord, added_by: str, category: str, user_id: str, happened_at: str, summary: str,
              evidence: list[dict] | None) -> HHEntry:
    _draft(r)
    if category not in CATEGORIES:
        raise ValueError(f"category must be one of {', '.join(CATEGORIES)}")
    u = db.get(User, user_id)
    if u is None or u.is_agent:
        raise ValueError("human contributions must name a human member")
    if r.group_id and not is_member(db, r.group_id, user_id):
        raise ValueError("the contributor must be a member of the record's group")
    e = HHEntry(record_id=r.id, category=category, user_id=user_id, happened_at=happened_at[:32],
                summary=summary.strip()[:2000], evidence=clean_evidence(evidence), added_by=added_by,
                confirmed_at=utcnow() if added_by == user_id else None)
    db.add(e)
    db.flush()
    return e


def confirm(db: Session, e: HHEntry, user_id: str) -> HHEntry:
    if e.user_id != user_id:
        raise PermissionError("only the named contributor can confirm their entry")
    r = db.get(HHRecord, e.record_id)
    _draft(r)  # type: ignore[arg-type]
    e.confirmed_at = e.confirmed_at or utcnow()
    db.flush()
    return e


def add_ai_use(db: Session, r: HHRecord, added_by: str | None, agent_or_model: str, tasks: list[str],
               source: str = "declared", detail: dict | None = None) -> HHAIUse:
    _draft(r)
    a = HHAIUse(record_id=r.id, agent_or_model=agent_or_model.strip()[:200] or "unnamed AI tool",
                tasks=[str(t)[:200] for t in tasks][:30], source=source, detail=detail or {}, added_by=added_by)
    db.add(a)
    db.flush()
    return a


def import_agent_audit(db: Session, r: HHRecord, actor_id: str) -> list[HHAIUse]:
    """Pull AI involvement (metadata only) from the agents audit log if agents.api offers `audit_summary`."""
    if not r.group_id:
        return []
    try:
        from agora.modules.agents import api as agents_api

        fn = getattr(agents_api, "audit_summary", None)
        rows = fn(db, r.group_id) if fn else []
    except ImportError:
        rows = []
    out = []
    for row in rows or []:
        out.append(add_ai_use(db, r, actor_id, str(row.get("agent_name") or row.get("agent_id") or "agent"),
                              [str(a) for a in row.get("actions", [])], "agents_audit",
                              {k: row.get(k) for k in ("agent_id", "count", "first_at", "last_at") if k in row}))
    return out


def entries(db: Session, record_id: str) -> list[HHEntry]:
    return list(db.execute(select(HHEntry).where(HHEntry.record_id == record_id)
                           .order_by(HHEntry.happened_at, HHEntry.created_at)).scalars())


def ai_uses(db: Session, record_id: str) -> list[HHAIUse]:
    return list(db.execute(select(HHAIUse).where(HHAIUse.record_id == record_id).order_by(HHAIUse.created_at)).scalars())


def _name(db: Session, user_id: str) -> str:
    u = db.get(User, user_id)
    return (u.display_name or "member") if u else "(deleted account)"


def entry_dict(db: Session, e: HHEntry) -> dict:
    return {"id": e.id, "category": e.category, "category_label": CATEGORIES[e.category], "user_id": e.user_id,
            "name": _name(db, e.user_id), "happened_at": e.happened_at, "summary": e.summary, "evidence": e.evidence,
            "confirmed": e.confirmed_at is not None, "confirmed_at": e.confirmed_at.isoformat() if e.confirmed_at else None,
            "added_by": e.added_by}


def ai_dict(a: HHAIUse) -> dict:
    return {"id": a.id, "agent_or_model": a.agent_or_model, "tasks": a.tasks, "source": a.source, "detail": a.detail}


def record_dict(db: Session, r: HHRecord) -> dict[str, Any]:
    return {"id": r.id, "item_id": r.item_id, "title": r.title, "group_id": r.group_id, "created_by": r.created_by,
            "status": r.status, "seal_id": r.seal_id, "record_sha256": r.record_sha256,
            "sealed_at": r.sealed_at.isoformat() if r.sealed_at else None,
            "human_contributions": [entry_dict(db, e) for e in entries(db, r.id)],
            "ai_involvement": [ai_dict(a) for a in ai_uses(db, r.id)], "statement": STATEMENT}


def seal(db: Session, r: HHRecord, user_id: str) -> HHRecord:
    _draft(r)
    es = entries(db, r.id)
    if not es:
        raise ValueError("add at least one human contribution first")
    if any(e.confirmed_at is None for e in es):
        raise ValueError("every contributor must confirm their entries before sealing")
    body = {k: v for k, v in record_dict(db, r).items() if k not in ("status", "seal_id", "record_sha256", "sealed_at")}
    r.record_sha256 = hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()
    try:
        from agora.modules.seal import api as seal_api

        r.seal_id = seal_api.seal_hash(db, user_id, r.record_sha256, "human_hand_record", {"humanhand_record_id": r.id})["seal_id"]
    except ImportError:
        r.seal_id = None
    r.status, r.sealed_at = "sealed", utcnow()
    db.flush()
    events.publish(db, "humanhand.sealed", {"record_id": r.id, "item_id": r.item_id, "seal_id": r.seal_id})
    return r
