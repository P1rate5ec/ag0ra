"""Title layer (claims + provenance), Terms attachment, transfers, and the Trail timeline."""
from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.groups import is_member

from . import terms as T
from .models import IPEdge, IPEvent, IPTerms, IPTitle
from .service import HEX64, own_vault_entry_ids

TITLE_STATEMENT = ("This page records claims and evidence made by members. It does not settle who owns anything. "
                   "It is not a patent, not an official copyright registration, and not legal advice, and it cannot "
                   "override the rights of a university, employer or funder.")
ITEM_KINDS = ("dataset", "model", "code", "analysis")
TOTAL_BPS = 10000


def _event(db: Session, title_id: str, kind: str, actor_id: str | None, data: dict | None = None) -> IPEvent:
    ev = IPEvent(title_id=title_id, kind=kind, actor_id=actor_id, data=data or {})
    db.add(ev)
    db.flush()
    return ev


def normalize_owners(owners: list[dict]) -> list[dict]:
    out, seen = [], set()
    for o in owners or []:
        uid = o.get("user_id") or None
        name = str(o.get("name") or "").strip()[:200]
        if not uid and not name:
            raise ValueError("each owner needs a user_id or a name")
        bps = o.get("share_bps")
        if not isinstance(bps, int) or isinstance(bps, bool) or bps < 0:
            raise ValueError("share_bps must be a non-negative integer (basis points)")
        key = uid or f"name:{name}"
        if key in seen:
            raise ValueError("duplicate owner")
        seen.add(key)
        out.append({"user_id": uid, "name": name, "share_bps": bps, "basis": str(o.get("basis") or "")[:300],
                    "role": str(o.get("role") or "owner")[:32]})
    if not out:
        raise ValueError("a title needs at least one owner")
    if sum(o["share_bps"] for o in out) != TOTAL_BPS:
        raise ValueError("owner shares must sum to exactly 10000 basis points")
    return out


def required_cosigners(t: IPTitle) -> set[str]:
    """Every listed human owner and every listed contributor with a user id must co-sign."""
    ids = {o["user_id"] for o in t.owners or [] if o.get("user_id")}
    ids |= {c for c in (t.meta or {}).get("contributor_ids", []) if c}
    return ids


def _recompute_status(t: IPTitle) -> None:
    if t.status == "disputed":
        return
    need = required_cosigners(t)
    t.status = "confirmed" if need and need <= set(t.cosigned_by or []) else "asserted"


def create_title(db: Session, created_by: str, item_kind: str, title: str, sha256_hex: str,
                 owners: list[dict] | None = None, group_id: str | None = None, meta: dict | None = None) -> IPTitle:
    meta = dict(meta or {})
    sha = (sha256_hex or "").lower()
    if item_kind not in ITEM_KINDS:
        raise ValueError(f"item_kind must be one of {', '.join(ITEM_KINDS)}")
    if not (title or "").strip():
        raise ValueError("title is required")
    if not HEX64.match(sha):
        raise ValueError("sha256 must be 64 hex characters")
    if group_id and not is_member(db, group_id, created_by):
        raise PermissionError("you are not a member of that group")
    meta["vault_entry_ids"] = own_vault_entry_ids(db, created_by, meta.get("vault_entry_ids"))
    rulebook_info = None
    if owners is None and group_id:
        try:
            from agora.modules.rulebooks import api as rb_api

            rulebook_info = rb_api.default_owners(db, group_id, meta.get("ledger_subject_id"))
        except ImportError:
            rulebook_info = None
        owners = rulebook_info["owners"] if rulebook_info else None
        if rulebook_info:
            meta["rulebook"] = {k: v for k, v in rulebook_info.items() if k not in ("owners", "statement")}
            meta["contributor_ids"] = [*(meta.get("contributor_ids") or []), *rulebook_info.get("contributor_ids", [])]
    if owners is None:
        owners = [{"user_id": created_by, "name": "", "share_bps": TOTAL_BPS, "basis": "creator's own claim"}]
    norm = normalize_owners(owners)
    meta["contributor_ids"] = sorted({str(c) for c in meta.get("contributor_ids") or [] if c})
    t = IPTitle(created_by=created_by, item_kind=item_kind, title=title.strip()[:300], sha256=sha, group_id=group_id,
                owners=norm, ownership_basis=str(meta.pop("ownership_basis", "") or "")[:2000],
                cosigned_by=[created_by] if created_by in {o["user_id"] for o in norm} else [], meta=meta)
    db.add(t)
    db.flush()
    try:
        from agora.modules.seal import api as seal_api

        t.seal_id = seal_api.seal_hash(db, created_by, sha, f"ip_title_{item_kind}", {"ipregistry_title_id": t.id})["seal_id"]
    except ImportError:
        t.seal_id = None
    _recompute_status(t)
    _event(db, t.id, "created", created_by, {"owners": norm, "status": t.status, "seal_id": t.seal_id,
                                             "rulebook": meta.get("rulebook")})
    events.publish(db, "ipregistry.title_created", {"title_id": t.id, "created_by": created_by,
                                                    "group_id": group_id, "item_kind": item_kind})
    return t


def cosign(db: Session, t: IPTitle, user_id: str) -> IPTitle:
    if user_id not in required_cosigners(t):
        raise PermissionError("only listed owners and contributors co-sign")
    if user_id not in (t.cosigned_by or []):
        t.cosigned_by = [*(t.cosigned_by or []), user_id]
        _event(db, t.id, "cosigned", user_id)
    _recompute_status(t)
    db.flush()
    return t


def dispute(db: Session, t: IPTitle, user_id: str, statement: str) -> IPTitle:
    parties = sorted({t.created_by, user_id} | {o["user_id"] for o in t.owners or [] if o.get("user_id")})
    dispute_id = None
    try:
        from agora.modules.governance import api as gov_api

        gid = t.group_id if t.group_id and all(is_member(db, t.group_id, p) for p in parties) else None
        dispute_id = gov_api.open_dispute(db, user_id, "ipregistry_title", t.id, parties, statement[:4000], gid)["id"]
    except ImportError:
        dispute_id = None
    t.status, t.dispute_id = "disputed", dispute_id
    _event(db, t.id, "disputed", user_id, {"dispute_id": dispute_id})
    db.flush()
    return t


def add_edge(db: Session, t: IPTitle, actor_id: str, parent_title_id: str | None = None, external: dict | None = None,
             licence: str | None = None, evidence: list | None = None, consent_ref: str | None = None) -> IPEdge:
    if bool(parent_title_id) == bool(external):
        raise ValueError("give exactly one of parent_title_id or external")
    if parent_title_id:
        if parent_title_id == t.id or db.get(IPTitle, parent_title_id) is None:
            raise ValueError("parent title not found")
    else:
        external = {"name": str((external or {}).get("name") or "")[:300], "url": str((external or {}).get("url") or "")[:1000],
                    "kind": str((external or {}).get("kind") or "dataset")[:32]}
        if not external["name"] and not external["url"]:
            raise ValueError("external source needs a name or url")
    lic = T.normalize_key(licence) if licence else None
    e = IPEdge(title_id=t.id, parent_title_id=parent_title_id, external=external, licence=lic,
               evidence=[str(x)[:500] for x in (evidence or [])][:50], consent_ref=(consent_ref or None), added_by=actor_id)
    db.add(e)
    db.flush()
    _event(db, t.id, "derived_from_added", actor_id, {"edge_id": e.id, "parent_title_id": parent_title_id})
    return e


def edges_of(db: Session, title_id: str) -> list[IPEdge]:
    return list(db.execute(select(IPEdge).where(IPEdge.title_id == title_id).order_by(IPEdge.created_at)).scalars())


def edge_dict(e: IPEdge) -> dict[str, Any]:
    return {"id": e.id, "relation": "derived_from", "title_id": e.title_id, "parent_title_id": e.parent_title_id,
            "external": e.external, "licence": e.licence, "evidence": e.evidence or [], "consent_ref": e.consent_ref,
            "added_by": e.added_by, "created_at": e.created_at.isoformat()}


def attach_terms(db: Session, t: IPTitle, actor_id: str, licence_key: str, field_of_use: str | None = None,
                 expires_on: str | None = None, custom_text: str | None = None, declared: dict | None = None) -> IPTerms:
    props = T.properties_for(licence_key, field_of_use, expires_on, declared)
    if props["licence_key"] == "custom" and not (custom_text or "").strip():
        raise ValueError("custom licence needs custom_text")
    prev = db.execute(select(IPTerms).where(IPTerms.title_id == t.id).order_by(IPTerms.version.desc())).scalars().first()
    for old in db.execute(select(IPTerms).where(IPTerms.title_id == t.id, IPTerms.active.is_(True))).scalars():
        old.active = False
    # the terms are bound to the item's fingerprint: hash(item sha256 + canonical terms)
    canon = json.dumps({"item_sha256": t.sha256, "properties": props, "custom_text": custom_text or ""}, sort_keys=True)
    th = hashlib.sha256(canon.encode()).hexdigest()
    row = IPTerms(title_id=t.id, version=(prev.version + 1) if prev else 1, licence_key=props["licence_key"],
                  properties=props, custom_text=custom_text or None, terms_sha256=th, attached_by=actor_id, active=True)
    db.add(row)
    db.flush()
    try:
        from agora.modules.seal import api as seal_api

        row.seal_id = seal_api.seal_hash(db, actor_id, th, "ip_terms", {"ipregistry_terms_id": row.id})["seal_id"]
    except ImportError:
        row.seal_id = None
    _event(db, t.id, "terms_attached", actor_id, {"terms_id": row.id, "version": row.version,
                                                  "licence_key": row.licence_key})
    db.flush()
    return row


def active_terms(db: Session, title_id: str) -> IPTerms | None:
    return db.execute(select(IPTerms).where(IPTerms.title_id == title_id, IPTerms.active.is_(True))).scalars().first()


def terms_dict(r: IPTerms | None) -> dict | None:
    if r is None:
        return None
    return {"id": r.id, "title_id": r.title_id, "version": r.version, "licence_key": r.licence_key,
            "licence_name": T.LICENCE_CATALOGUE[r.licence_key]["name"], "summary": T.LICENCE_CATALOGUE[r.licence_key]["summary"],
            "properties": r.properties, "custom_text": r.custom_text, "terms_sha256": r.terms_sha256,
            "seal_id": r.seal_id, "active": r.active, "attached_by": r.attached_by, "created_at": r.created_at.isoformat()}


def record_transfer(db: Session, t: IPTitle, from_owner: str, to_owner: str, deal_id: str, terms_id: str | None) -> IPEvent:
    """Move `from_owner`'s whole share to `to_owner` (called by escrow when a deal completes). Terms travel."""
    owners = [dict(o) for o in t.owners or []]
    src = next((o for o in owners if o.get("user_id") == from_owner), None)
    if src is None:
        raise ValueError("from_owner is not an owner of this title")
    if terms_id and (r := db.get(IPTerms, terms_id)) is not None and r.title_id != t.id:
        raise ValueError("terms belong to another title")
    dst = next((o for o in owners if o.get("user_id") == to_owner), None)
    if dst:
        dst["share_bps"] += src["share_bps"]
        owners.remove(src)
    else:
        src.update({"user_id": to_owner, "name": "", "basis": f"transfer via deal {deal_id}"})
    t.owners = normalize_owners(owners)
    t.cosigned_by = [u for u in (t.cosigned_by or []) if u != from_owner] + ([to_owner] if to_owner not in (t.cosigned_by or []) else [])
    active = active_terms(db, t.id)
    ev = _event(db, t.id, "transfer", from_owner, {"from_owner": from_owner, "to_owner": to_owner, "deal_id": deal_id,
                                                  "terms_id": terms_id or (active.id if active else None)})
    _recompute_status(t)
    events.publish(db, "ipregistry.transferred", {"title_id": t.id, "from_owner": from_owner, "to_owner": to_owner,
                                                  "deal_id": deal_id})
    return ev


def history(db: Session, title_id: str, kinds: tuple[str, ...] | None = None) -> list[dict]:
    rows = db.execute(select(IPEvent).where(IPEvent.title_id == title_id).order_by(IPEvent.created_at)).scalars()
    return [{"id": e.id, "kind": e.kind, "actor_id": e.actor_id, "data": e.data, "at": e.created_at.isoformat()}
            for e in rows if not kinds or e.kind in kinds]


def can_view(db: Session, t: IPTitle, user_id: str | None) -> bool:
    if user_id is None:
        return False
    if t.created_by == user_id or user_id in required_cosigners(t):
        return True
    if (t.meta or {}).get("visibility") == "public":
        return True
    return bool(t.group_id) and is_member(db, t.group_id, user_id)  # type: ignore[arg-type]


def is_owner(t: IPTitle, user_id: str) -> bool:
    return user_id == t.created_by or user_id in {o.get("user_id") for o in t.owners or []}


def title_dict(db: Session, t: IPTitle) -> dict[str, Any]:
    need = required_cosigners(t)
    label = {"asserted": "asserted, not confirmed", "confirmed": "co-signed by all listed owners and contributors",
             "disputed": "disputed"}[t.status]
    return {"id": t.id, "item_kind": t.item_kind, "title": t.title, "sha256": t.sha256, "seal_id": t.seal_id,
            "group_id": t.group_id, "created_by": t.created_by, "owners": t.owners, "ownership_basis": t.ownership_basis,
            "contributor_ids": (t.meta or {}).get("contributor_ids", []), "rulebook": (t.meta or {}).get("rulebook"),
            "status": t.status, "status_label": label, "cosigned_by": t.cosigned_by or [],
            "awaiting_cosign": sorted(need - set(t.cosigned_by or [])), "dispute_id": t.dispute_id,
            "derived_from": [edge_dict(e) for e in edges_of(db, t.id)], "terms": terms_dict(active_terms(db, t.id)),
            "transfers": history(db, t.id, ("transfer",)), "created_at": t.created_at.isoformat(),
            "statement": TITLE_STATEMENT}
