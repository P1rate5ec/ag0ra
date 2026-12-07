"""Trail layer: one time-ordered timeline of what existed when and who did what, for a Title or a legacy record.

Sources: seals (seal.api), the contribution ledger (ledger.api.contributions_for), vault entry timestamps via
vault.api.entry_seal_id + seal.api (never content), and registry events. Every source is optional.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from agora.core.ids import utcnow

from . import titles as TT
from .models import IPRecord, IPTerms, IPTitle
from .service import STATEMENT, ledger_visible_to

TRAIL_STATEMENT = ("This timeline shows when fingerprints, ledger entries and registry events were recorded. A "
                   "timestamp proves a file existed unchanged no later than that moment; it does not prove who made "
                   "it, who owns it, or that it is original, and gives no patent priority. " + STATEMENT)


def _iso(v: Any) -> str:
    return v.isoformat() if hasattr(v, "isoformat") else str(v or "")


def _seal_entry(db: Session, seal_id: str | None, source: str, ref: dict) -> dict | None:
    if not seal_id:
        return None
    try:
        from agora.modules.seal import api as seal_api

        s = seal_api.get_seal(db, seal_id)
    except ImportError:
        return None
    if not s:
        return None
    return {"at": _iso(s["created_at"]), "source": source, "kind": "sealed", "actor_id": s["owner_id"],
            "sha256": s["sha256"], "seal_id": seal_id, "ref": ref}


def _ledger(db: Session, meta: dict, owner_id: str | None) -> list[dict]:
    sid = (meta or {}).get("ledger_subject_id")
    if not sid:
        return []
    try:
        from agora.modules.ledger import api as ledger_api

        entries = ledger_api.contributions_for(db, meta.get("ledger_subject_kind", "project"), sid)
    except Exception:  # noqa: BLE001 - ledger missing or failing: the trail is still useful
        return []
    return [{"at": str(e.get("date") or ""), "source": "ledger", "kind": f"contribution:{e.get('kind')}",
             "actor_id": e.get("user_id"), "status": e.get("status"), "hashes": e.get("hashes") or [],
             "ref": {"ledger_contribution_id": e.get("id")}} for e in ledger_visible_to(db, entries, owner_id)]


def _vault(db: Session, meta: dict, owner_id: str | None) -> list[dict]:
    """Only the item creator's own vault entries (also checked at creation; this covers rows stored before that)."""
    out = []
    for entry_id in (meta or {}).get("vault_entry_ids", [])[:200]:
        try:
            from agora.modules.vault import api as vault_api

            mine = owner_id is not None and vault_api.entry_owner_id(db, entry_id) == owner_id
            seal_id = vault_api.entry_seal_id(db, entry_id) if mine else None
        except ImportError:
            return out
        e = _seal_entry(db, seal_id, "vault", {"vault_entry_id": entry_id})
        if e:
            out.append(e)
    return out


def trail_for(db: Session, item_id: str) -> list[dict]:
    """Time-ordered events for a Title id or a legacy IP record id ([] if unknown). Metadata only."""
    items: list[dict | None] = []
    t = db.get(IPTitle, item_id)
    if t is not None:
        items.append(_seal_entry(db, t.seal_id, "seal", {"title_id": t.id}))
        items += [{"at": h["at"], "source": "registry", "kind": h["kind"], "actor_id": h["actor_id"],
                   "ref": {"event_id": h["id"], **{k: v for k, v in h["data"].items() if k != "owners"}}}
                  for h in TT.history(db, t.id)]
        for r in db.query(IPTerms).filter(IPTerms.title_id == t.id):
            items.append(_seal_entry(db, r.seal_id, "seal", {"terms_id": r.id, "version": r.version}))
        items += _ledger(db, t.meta or {}, t.created_by) + _vault(db, t.meta or {}, t.created_by)
    else:
        rec = db.get(IPRecord, item_id)
        if rec is None:
            return []
        items.append(_seal_entry(db, rec.seal_id, "seal", {"record_id": rec.id}))
        items.append({"at": rec.created_at.isoformat(), "source": "registry", "kind": "record_registered",
                      "actor_id": rec.owner_id, "ref": {"record_id": rec.id}})
        items += _ledger(db, rec.meta or {}, rec.owner_id) + _vault(db, rec.meta or {}, rec.owner_id)
    return sorted([i for i in items if i], key=lambda i: (i["at"], i["source"], i["kind"]))


def export_trail(db: Session, item_id: str) -> dict:
    trail = trail_for(db, item_id)
    proofs = {}
    try:
        from agora.modules.seal import api as seal_api

        for e in trail:
            if e.get("seal_id") and e["seal_id"] not in proofs:
                proofs[e["seal_id"]] = seal_api.proof_bundle(db, e["seal_id"])
    except ImportError:
        proofs = {}
    return {"format": "agora-ip-trail/v1", "exported_at": utcnow().isoformat(), "item_id": item_id,
            "statement": TRAIL_STATEMENT, "trail": trail, "proofs": proofs,
            "how_to_verify": "Each seal proof bundle verifies offline with Agora's seal verify.py."}
