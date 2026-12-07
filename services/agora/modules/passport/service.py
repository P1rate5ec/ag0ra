"""Passport building and Standing Terms."""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import groups as core_groups
from agora.core.errors import BadRequest, NotFound
from agora.core.ids import utcnow

from . import identity, signing
from .models import PassportPrefs, PassportTest, StandingTerms

VALID_HOURS = 24
MAX_OFFERS = 20
MAX_TESTS_SHOWN = 50


def record_test(db: Session, agent_id: str, test_kind: str, name: str, result: str, evidence_ref: str = "", agent_version: str = "") -> str:
    if identity.resolve(db, agent_id) is None:
        raise NotFound("agent not found")
    row = PassportTest(agent_id=agent_id, test_kind=str(test_kind)[:48], name=str(name)[:200], result=str(result)[:64],
                       evidence_ref=str(evidence_ref)[:300], agent_version=str(agent_version)[:64])
    db.add(row)
    db.flush()
    return row.id


def set_owner_display(db: Session, owner_id: str, agent_id: str, owner_display: str) -> PassportPrefs:
    info = identity.resolve(db, agent_id)
    if info is None or info["owner_id"] != owner_id:
        raise NotFound("agent not found")
    if owner_display not in ("name", "pen_name"):
        raise BadRequest("owner_display must be name or pen_name")
    row = db.execute(select(PassportPrefs).where(PassportPrefs.agent_id == agent_id)).scalar_one_or_none()
    if row is None:
        row = PassportPrefs(agent_id=agent_id, owner_id=owner_id)
        db.add(row)
    row.owner_display = owner_display
    db.flush()
    return row


def build_passport(db: Session, agent_id: str, *, sign: bool = True) -> dict[str, Any]:
    info = identity.resolve(db, agent_id)
    if info is None:
        raise NotFound("agent not found")
    prefs = db.execute(select(PassportPrefs).where(PassportPrefs.agent_id == agent_id)).scalar_one_or_none()
    scopes, n_groups = identity.scopes_and_groups(db, info)
    tests = db.execute(select(PassportTest).where(PassportTest.agent_id == agent_id).order_by(PassportTest.created_at.desc())
                       .limit(MAX_TESTS_SHOWN)).scalars().all()
    now = utcnow()
    revoked_tokens = 0
    if info["kind"] == "byoagent":
        from agora.modules.byoagent.models import ByoToken

        revoked_tokens = len(db.execute(select(ByoToken.id).where(ByoToken.agent_id == agent_id, ByoToken.revoked_at.is_not(None))).all())
    doc: dict[str, Any] = {
        "passport_version": 1, "issuer": "agora", "agent_id": agent_id, "name": info["name"], "is_ai": True, "kind": info["kind"],
        "status": info["status"], "created_at": info["created_at"].isoformat() if info["created_at"] else None,
        "owner": identity.owner_label(db, info["owner_id"], prefs.owner_display if prefs else "name"),
        "permissions": {"scopes": scopes, "groups_may_post_count": n_groups,
                        "never": ["send connect requests", "act without owner approval", "spend beyond its allowance"]},
        "tests_passed": [{"kind": t.test_kind, "name": t.name, "result": t.result, "evidence_ref": t.evidence_ref,
                          "agent_version": t.agent_version, "at": t.created_at.isoformat()} for t in tests],
        "track_record": identity.track_record(db, info),
        "revocations": {"agent_revoked": info["status"] == "revoked",
                        "agent_revoked_at": info["revoked_at"].isoformat() if info["revoked_at"] else None, "tokens_revoked": revoked_tokens},
        "issued_at": now.isoformat(), "valid_until": (now + timedelta(hours=VALID_HOURS)).isoformat(),
        "notice": "Summary computed by Agora from its own logs. It is not a guarantee of quality and not legal advice.",
    }
    if sign:
        doc["signature"] = signing.sign(doc)
    return doc


def owner_groups(db: Session, owner_id: str, agent_id: str) -> list[dict[str, str]]:
    """Owner-only: the groups the passport counts (names are not shown publicly)."""
    info = identity.resolve(db, agent_id)
    if info is None or info["owner_id"] != owner_id:
        raise NotFound("agent not found")
    return [{"group_id": g.id, "name": g.name} for g in identity.postable_groups(db, info)]


# ---------------------------------------------------------------- standing terms

def _clean_offer(o: Any) -> dict[str, Any]:
    if not isinstance(o, dict):
        raise BadRequest("each offer must be an object")
    rt = str(o.get("request_type", "")).strip()[:64]
    price = o.get("price_minor", 0)
    hours = o.get("response_hours", 72)
    if not rt:
        raise BadRequest("request_type required")
    if isinstance(price, bool) or not isinstance(price, int) or not 0 <= price <= 10**9:
        raise BadRequest("price_minor must be an integer >= 0 (0 = free)")
    if isinstance(hours, bool) or not isinstance(hours, int) or not 1 <= hours <= 24 * 90:
        raise BadRequest("response_hours must be 1 to 2160")
    limits = o.get("limits") or {}
    if not isinstance(limits, dict) or len(limits) > 10:
        raise BadRequest("limits must be a small object")
    return {"request_type": rt, "description": str(o.get("description", ""))[:500], "price_minor": price,
            "currency": str(o.get("currency", "CAD")).upper()[:8], "response_hours": hours,
            "limits": {str(k)[:40]: (v if isinstance(v, (int, float, bool)) else str(v)[:100]) for k, v in limits.items()}}


def publish_terms(db: Session, publisher_id: str, kind: str, subject_id: str, offers: list[Any]) -> dict[str, Any]:
    if kind == "user":
        if subject_id != publisher_id:
            raise NotFound("not found")
    elif kind == "group":
        core_groups.require_group_admin(db, subject_id, publisher_id)
    else:
        raise BadRequest("kind must be user or group")
    if len(offers) > MAX_OFFERS:
        raise BadRequest(f"at most {MAX_OFFERS} offers")
    clean = [_clean_offer(o) for o in offers]
    row = db.execute(select(StandingTerms).where(StandingTerms.subject_kind == kind, StandingTerms.subject_id == subject_id)).scalar_one_or_none()
    if row is None:
        row = StandingTerms(subject_kind=kind, subject_id=subject_id, published_by=publisher_id)
        db.add(row)
    row.offers, row.enabled, row.published_by = clean, True, publisher_id
    db.flush()
    return get_terms(db, kind, subject_id) or {}


def withdraw_terms(db: Session, publisher_id: str, kind: str, subject_id: str) -> None:
    if kind == "group":
        core_groups.require_group_admin(db, subject_id, publisher_id)
    elif kind != "user" or subject_id != publisher_id:
        raise NotFound("not found")
    row = db.execute(select(StandingTerms).where(StandingTerms.subject_kind == kind, StandingTerms.subject_id == subject_id)).scalar_one_or_none()
    if row is not None:
        row.enabled = False
        db.flush()


def get_terms(db: Session, kind: str, subject_id: str) -> dict[str, Any] | None:
    row = db.execute(select(StandingTerms).where(StandingTerms.subject_kind == kind, StandingTerms.subject_id == subject_id,
                                                 StandingTerms.enabled.is_(True))).scalar_one_or_none()
    if row is None:
        return None
    return {"subject_kind": kind, "subject_id": subject_id, "offers": row.offers, "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            "notice": "A card of what outside agents may ask for. It is not a contract; Agora holds no money. Paid requests go through escrow."}
