"""Functions other modules may call. Every dict carries `statement`: evidence, not a patent or registration."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import service
from . import terms as _terms
from . import titles as _titles
from . import trail as _trail
from .models import IPEvent, IPRecord, IPTitle

LICENCE_CATALOGUE = _terms.LICENCE_CATALOGUE
TITLE_STATEMENT = _titles.TITLE_STATEMENT

STATEMENT = service.STATEMENT


def register(db: Session, owner_id: str, kind: str, title: str, sha256_hex: str, license: str,
             contributors: list[dict] | None, meta: dict | None = None) -> dict:
    """Create a sealed record. `meta` may carry description, visibility (private|group|public), group_id,
    license_text (for license "custom"), ledger_subject_kind/ledger_subject_id; the rest is stored as-is.
    Raises ValueError (bad input) or PermissionError (group visibility without membership)."""
    return service.to_dict(db, service.register(db, owner_id, kind, title, sha256_hex, license, contributors, meta))


def get_record(db: Session, record_id: str, viewer_id: str | None = None) -> dict | None:
    rec = db.get(IPRecord, record_id)
    if rec is None or not service.can_view(db, rec, viewer_id):
        return None
    return service.to_dict(db, rec)


def records_for_hash(db: Session, sha256_hex: str, viewer_id: str | None = None) -> list[dict]:
    rows = db.execute(select(IPRecord).where(IPRecord.sha256 == sha256_hex.lower())).scalars()
    return [service.to_dict(db, r) for r in rows if service.can_view(db, r, viewer_id)]


def export_bundle(db: Session, record_id: str) -> dict | None:
    rec = db.get(IPRecord, record_id)
    return service.export_bundle(db, rec) if rec else None


def export_user_data(db: Session, user_id: str) -> dict:
    owned = db.execute(select(IPRecord).where(IPRecord.owner_id == user_id)).scalars().all()
    others = [r for r in db.execute(select(IPRecord).where(IPRecord.owner_id != user_id)).scalars()
              if any(c.get("user_id") == user_id for c in r.contributors or [])]
    titles = [t for t in db.execute(select(IPTitle)).scalars()
              if t.created_by == user_id or user_id in _titles.required_cosigners(t)]
    return {"statement": STATEMENT, "records": [service.to_dict(db, r) for r in owned],
            "contributor_on": [service.to_dict(db, r) for r in others],
            "titles": [_titles.title_dict(db, t) for t in titles]}


def delete_user_data(db: Session, user_id: str) -> None:
    """Delete own records (the bare seal hash stays in the seal log); remove the user from others' contributor
    lists, keeping the role with name "(deleted account)" so the record stays truthful about a contribution."""
    for r in db.execute(select(IPRecord).where(IPRecord.owner_id == user_id)).scalars():
        db.delete(r)
    for r in db.execute(select(IPRecord)).scalars():
        if any(c.get("user_id") == user_id for c in r.contributors or []):
            r.contributors = [{**c, "user_id": None, "name": "(deleted account)"} if c.get("user_id") == user_id
                              else c for c in r.contributors]
    # Titles: claims by others stay truthful; the person is anonymised, shares stay with "(deleted account)".
    for t in db.execute(select(IPTitle)).scalars():
        if t.created_by == user_id or user_id in _titles.required_cosigners(t):
            t.owners = [{**o, "user_id": None, "name": "(deleted account)"} if o.get("user_id") == user_id else o
                        for o in t.owners or []]
            t.cosigned_by = [u for u in t.cosigned_by or [] if u != user_id]
            t.meta = {**(t.meta or {}), "contributor_ids": [c for c in (t.meta or {}).get("contributor_ids", [])
                                                             if c != user_id]}
            if t.created_by == user_id:
                t.created_by = "(deleted account)"
    for ev in db.execute(select(IPEvent).where(IPEvent.actor_id == user_id)).scalars():
        ev.actor_id = None
    db.flush()


# ---- Title / Terms / Trail (wave 2). Every result carries a statement: claims, not ownership. ----

def create_title(db: Session, created_by: str, item_kind: str, title: str, sha256_hex: str,
                 owners: list[dict] | None = None, group_id: str | None = None, meta: dict | None = None) -> dict:
    """Register a Title (dataset|model|code|analysis). owners [{user_id|None, name, share_bps, basis}] must sum to
    exactly 10000. With group_id and owners=None, defaults come from the group's active rulebook. meta may carry
    contributor_ids (must co-sign), ownership_basis, ledger_subject_id/_kind, vault_entry_ids, visibility."""
    return _titles.title_dict(db, _titles.create_title(db, created_by, item_kind, title, sha256_hex, owners, group_id, meta))


def get_title(db: Session, item_id: str, viewer_id: str | None = None) -> dict | None:
    """Title page; with viewer_id visibility is enforced, without it the caller has checked access."""
    t = db.get(IPTitle, item_id)
    if t is None or (viewer_id is not None and not _titles.can_view(db, t, viewer_id)):
        return None
    return _titles.title_dict(db, t)


def cosign_title(db: Session, item_id: str, user_id: str) -> dict:
    return _titles.title_dict(db, _titles.cosign(db, _must(db, item_id), user_id))


def dispute_title(db: Session, item_id: str, user_id: str, statement: str) -> dict:
    return _titles.title_dict(db, _titles.dispute(db, _must(db, item_id), user_id, statement))


def add_derived_from(db: Session, item_id: str, actor_id: str, parent_item_id: str | None = None,
                     external: dict | None = None, licence: str | None = None, evidence: list | None = None,
                     consent_ref: str | None = None) -> dict:
    return _titles.edge_dict(_titles.add_edge(db, _must(db, item_id), actor_id, parent_item_id, external, licence,
                                              evidence, consent_ref))


def provenance(db: Session, item_id: str) -> list[dict]:
    """Direct derived_from edges of a title (parents are Title ids or external sources)."""
    return [_titles.edge_dict(e) for e in _titles.edges_of(db, item_id)]


def attach_terms(db: Session, item_id: str, actor_id: str, licence_key: str, field_of_use: str | None = None,
                 expires_on: str | None = None, custom_text: str | None = None, declared: dict | None = None) -> dict:
    """Attach (or replace, versioned) the active licence. Raises ValueError for unknown keys / missing fields."""
    return _titles.terms_dict(_titles.attach_terms(db, _must(db, item_id), actor_id, licence_key, field_of_use,
                                                   expires_on, custom_text, declared))  # type: ignore[return-value]


def active_terms(db: Session, item_id: str) -> dict | None:
    return _titles.terms_dict(_titles.active_terms(db, item_id))


def record_transfer(db: Session, item_id: str, from_owner: str, to_owner: str, deal_id: str, terms_id: str | None) -> dict:
    """Escrow calls this when a deal completes: from_owner's share moves to to_owner; the terms travel."""
    ev = _titles.record_transfer(db, _must(db, item_id), from_owner, to_owner, deal_id, terms_id)
    return {"event_id": ev.id, "title_id": item_id, **ev.data, "statement": TITLE_STATEMENT}


def terms_conflicts(parent_terms: dict | None, intended_use: dict | str) -> list[str]:
    """Conflict codes between upstream terms and an intended use (see terms.terms_conflicts)."""
    return _terms.terms_conflicts(parent_terms, intended_use)


def trail_for(db: Session, item_id: str) -> list[dict]:
    """Unified timeline for a Title or legacy record id: seals, ledger, vault timestamps, registry events."""
    return _trail.trail_for(db, item_id)


def export_trail(db: Session, item_id: str) -> dict:
    return _trail.export_trail(db, item_id)


def _must(db: Session, item_id: str) -> IPTitle:
    t = db.get(IPTitle, item_id)
    if t is None:
        raise ValueError("title not found")
    return t


def licence_properties(licence_key: str, field_of_use: str | None = None, expires_on: str | None = None) -> dict:
    """Machine-readable properties of a catalogue licence (ValueError for unknown keys)."""
    return _terms.properties_for(licence_key, field_of_use, expires_on)


def normalize_use(intended_use: dict | str) -> dict:
    """{purpose: research|commercial|redistribution, field, on (YYYY-MM-DD), derivative} (ValueError if bad)."""
    return _terms.normalize_use(intended_use)
