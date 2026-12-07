"""Collaboration agreements: plain-language, versioned, signed by every party (not legal advice)."""
from __future__ import annotations

import hashlib
import json
import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events, groups
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.notify import notify

from .models import LedgerAgreement, LedgerAgreementVersion, LedgerSignature

log = logging.getLogger("agora.ledger")

DISCLAIMER = (
    "This is a plain-language agreement between collaborators. It is not legal advice and may not be a "
    "legally binding contract; talk to a lawyer or your institution's research office if you need that."
)

SECTION_KEYS = ["goals", "roles", "authorship", "data_sharing", "code_sharing", "changes"]

TEMPLATE: dict[str, str] = {
    "goals": "What we want to achieve together, and by when:",
    "roles": "Who does what (one line per person):",
    "authorship": "How authorship order is decided and how it changes if contributions change:",
    "data_sharing": "Who may use the data, where it is stored, what may be shared outside the group:",
    "code_sharing": "Who may use the code, licence for release, who maintains it:",
    "changes": "Changes need everyone's signature on a new version. Anyone may leave or end this agreement by telling the group.",
}


def template() -> dict[str, Any]:
    return {"sections": dict(TEMPLATE), "disclaimer": DISCLAIMER}


def _agreement(db: Session, agreement_id: str) -> LedgerAgreement:
    a = db.get(LedgerAgreement, agreement_id)
    if a is None:
        raise NotFound("agreement not found")
    return a


def get_agreement(db: Session, agreement_id: str, user_id: str) -> LedgerAgreement:
    a = _agreement(db, agreement_id)
    groups.require_member(db, a.group_id, user_id)
    return a


def _version(db: Session, agreement_id: str, version: int) -> LedgerAgreementVersion:
    v = db.execute(select(LedgerAgreementVersion).where(
        LedgerAgreementVersion.agreement_id == agreement_id, LedgerAgreementVersion.version == version)).scalar_one_or_none()
    if v is None:
        raise NotFound("version not found")
    return v


def _clean_sections(sections: dict[str, Any] | None) -> dict[str, str]:
    out = dict(TEMPLATE)
    for k, val in (sections or {}).items():
        if k not in SECTION_KEYS and not k.startswith("x_"):
            raise BadRequest(f"unknown section {k}")
        out[k] = str(val)[:4000]
    return out


def _check_order(db: Session, group_id: str, order: list[str] | None) -> list[str]:
    order = list(dict.fromkeys(order or []))
    members = set(groups.member_ids(db, group_id))
    if any(u not in members for u in order):
        raise BadRequest("authorship order may only list group members")
    return order


def create_agreement(db: Session, group_id: str, user_id: str, title: str = "Collaboration agreement",
                     sections: dict[str, Any] | None = None, authorship_order: list[str] | None = None) -> LedgerAgreement:
    groups.require_member(db, group_id, user_id)
    a = LedgerAgreement(group_id=group_id, title=title[:300], created_by=user_id)
    db.add(a)
    db.flush()
    db.add(LedgerAgreementVersion(
        agreement_id=a.id, version=1, sections=_clean_sections(sections), created_by=user_id,
        authorship_order=_check_order(db, group_id, authorship_order), parties=groups.member_ids(db, group_id, humans_only=True)))
    db.flush()
    return a


def edit_draft(db: Session, agreement_id: str, user_id: str, sections: dict[str, Any] | None = None,
               authorship_order: list[str] | None = None, change_note: str | None = None) -> LedgerAgreementVersion:
    a = get_agreement(db, agreement_id, user_id)
    v = _version(db, agreement_id, a.current_version)
    if v.status != "draft":
        raise Conflict("only a draft can be edited; use amend to start a new version")
    if sections is not None:
        v.sections = {**v.sections, **_clean_sections({**v.sections, **sections})}
    if authorship_order is not None:
        v.authorship_order = _check_order(db, a.group_id, authorship_order)
    if change_note is not None:
        v.change_note = change_note[:1000]
    db.flush()
    return v


def amend(db: Session, agreement_id: str, user_id: str, change_note: str = "") -> LedgerAgreementVersion:
    """Start a new draft version, copied from the newest one. Allowed once the current version is active."""
    a = get_agreement(db, agreement_id, user_id)
    if a.status == "ended":
        raise Conflict("agreement has ended")
    cur = _version(db, agreement_id, a.current_version)
    if cur.status in ("draft", "proposed"):
        raise Conflict("finish or withdraw the pending version first")
    base = _version(db, agreement_id, a.active_version) if a.active_version else cur
    nv = LedgerAgreementVersion(
        agreement_id=a.id, version=a.current_version + 1, sections=dict(base.sections), created_by=user_id,
        authorship_order=list(base.authorship_order), change_note=change_note[:1000],
        parties=groups.member_ids(db, a.group_id, humans_only=True))
    db.add(nv)
    a.current_version = nv.version
    db.flush()
    return nv


def propose(db: Session, agreement_id: str, user_id: str) -> LedgerAgreementVersion:
    a = get_agreement(db, agreement_id, user_id)
    v = _version(db, agreement_id, a.current_version)
    if v.status != "draft":
        raise Conflict("version is not a draft")
    v.parties = groups.member_ids(db, a.group_id, humans_only=True)
    if len(v.parties) < 2:
        raise BadRequest("an agreement needs at least two human parties")
    v.status = "proposed"
    if a.active_version is None:
        a.status = "proposed"
    for p in v.parties:
        if p != user_id:
            notify(db, p, "ledger.agreement_proposed", "Collaboration agreement to sign",
                   "A new agreement version needs your review.", {"agreement_id": a.id, "version": v.version})
    events.publish(db, "ledger.agreement_proposed", {"agreement_id": a.id, "group_id": a.group_id, "version": v.version})
    db.flush()
    return v


def withdraw(db: Session, agreement_id: str, user_id: str) -> LedgerAgreementVersion:
    """Pull a proposed version back to draft (existing signatures are discarded)."""
    a = get_agreement(db, agreement_id, user_id)
    v = _version(db, agreement_id, a.current_version)
    if v.status != "proposed":
        raise Conflict("nothing to withdraw")
    for s in db.execute(select(LedgerSignature).where(LedgerSignature.version_id == v.id)).scalars():
        db.delete(s)
    v.status = "draft"
    if a.active_version is None:
        a.status = "draft"
    db.flush()
    return v


def _seal(db: Session, a: LedgerAgreement, v: LedgerAgreementVersion, sigs: list[LedgerSignature]) -> None:
    payload = json.dumps({
        "agreement_id": a.id, "group_id": a.group_id, "version": v.version, "sections": v.sections,
        "authorship_order": v.authorship_order, "parties": v.parties,
        "signatures": sorted((s.user_id, s.signed_at.isoformat()) for s in sigs), "disclaimer": DISCLAIMER,
    }, sort_keys=True).encode()
    v.sha256 = hashlib.sha256(payload).hexdigest()
    try:
        from agora.modules.seal import api as seal_api

        res = seal_api.seal_payload(db, v.created_by, payload, "collaboration_agreement",
                                    {"agreement_id": a.id, "version": v.version, "group_id": a.group_id})
        v.seal_id = res.get("seal_id")
        v.sha256 = res.get("sha256") or v.sha256
    except Exception:  # noqa: BLE001 - seal module missing or failing: keep the local hash
        log.info("seal unavailable for agreement %s, local sha256 only", a.id)


def sign(db: Session, agreement_id: str, user_id: str, version: int | None = None) -> dict[str, Any]:
    a = get_agreement(db, agreement_id, user_id)
    v = _version(db, agreement_id, version or a.current_version)
    if v.status != "proposed":
        raise Conflict("this version is not open for signing")
    if user_id not in v.parties:
        raise Forbidden("you are not a party to this version")
    if db.execute(select(LedgerSignature).where(LedgerSignature.version_id == v.id, LedgerSignature.user_id == user_id)).scalar_one_or_none():
        raise Conflict("already signed")
    db.add(LedgerSignature(version_id=v.id, user_id=user_id))
    db.flush()
    sigs = list(db.execute(select(LedgerSignature).where(LedgerSignature.version_id == v.id)).scalars())
    activated = {s.user_id for s in sigs} >= set(v.parties)
    if activated:
        if a.active_version is not None:
            old = _version(db, agreement_id, a.active_version)
            old.status = "superseded"
        v.status = "active"
        a.active_version = v.version
        a.status = "active" if v.version == 1 else "amended"
        _seal(db, a, v, sigs)
        events.publish(db, "ledger.agreement_active", {"agreement_id": a.id, "group_id": a.group_id, "version": v.version})
    db.flush()
    return {"signed": len(sigs), "needed": len(v.parties), "activated": activated}


def end(db: Session, agreement_id: str, user_id: str) -> LedgerAgreement:
    a = get_agreement(db, agreement_id, user_id)
    a.status = "ended"
    events.publish(db, "ledger.agreement_ended", {"agreement_id": a.id, "group_id": a.group_id, "by": user_id})
    db.flush()
    return a


def agreement_dict(db: Session, a: LedgerAgreement, include_versions: bool = True) -> dict[str, Any]:
    out: dict[str, Any] = {"id": a.id, "group_id": a.group_id, "title": a.title, "status": a.status,
                           "current_version": a.current_version, "active_version": a.active_version,
                           "disclaimer": DISCLAIMER}
    if include_versions:
        versions = db.execute(select(LedgerAgreementVersion).where(LedgerAgreementVersion.agreement_id == a.id)
                              .order_by(LedgerAgreementVersion.version)).scalars().all()
        out["versions"] = []
        for v in versions:
            signed = list(db.execute(select(LedgerSignature.user_id).where(LedgerSignature.version_id == v.id)).scalars())
            out["versions"].append({
                "version": v.version, "status": v.status, "sections": v.sections, "authorship_order": v.authorship_order,
                "parties": v.parties, "signed_by": signed, "change_note": v.change_note, "seal_id": v.seal_id, "sha256": v.sha256})
    return out


def agreements_for_group(db: Session, group_id: str) -> list[LedgerAgreement]:
    return list(db.execute(select(LedgerAgreement).where(LedgerAgreement.group_id == group_id)
                           .order_by(LedgerAgreement.created_at)).scalars())


def authorship_order(db: Session, group_id: str) -> list[str]:
    """Authorship order of the newest active agreement of the group, or []."""
    for a in reversed(agreements_for_group(db, group_id)):
        if a.status in ("active", "amended") and a.active_version:
            return list(_version(db, a.id, a.active_version).authorship_order)
    return []
