"""IP registry: sealed, timestamped records of who made what and when."""
from __future__ import annotations

import re

from sqlalchemy.orm import Session

from agora.core import events
from agora.core.groups import is_member
from agora.core.ids import utcnow

from .models import IPRecord

STATEMENT = ("This record is evidence of who made what and when (a content fingerprint with a timestamp). "
             "It is not a patent, not an official copyright registration, and not legal advice.")
KINDS = ("idea", "dataset", "code", "result")
LICENSES = {
    "CC-BY-4.0": "Creative Commons Attribution 4.0 International",
    "CC0-1.0": "Creative Commons Zero 1.0 Universal (public domain dedication)",
    "MIT": "MIT License",
    "Apache-2.0": "Apache License 2.0",
    "custom": "Custom terms (see license_text)",
}
LICENSE_ALIASES = {"CC-BY": "CC-BY-4.0", "CC0": "CC0-1.0", "APACHE": "Apache-2.0", "APACHE2": "Apache-2.0"}
VISIBILITY = ("private", "group", "public")
HEX64 = re.compile(r"^[0-9a-f]{64}$")


def normalize_license(lic: str) -> str:
    lic = (lic or "").strip()
    lic = LICENSE_ALIASES.get(lic.upper(), lic)
    if lic not in LICENSES:
        raise ValueError(f"license must be one of {', '.join(LICENSES)}")
    return lic


def normalize_contributors(contributors: list[dict] | None) -> list[dict]:
    out = []
    for c in contributors or []:
        name = str(c.get("name") or "").strip()[:200]
        uid = c.get("user_id")
        if not name and not uid:
            raise ValueError("each contributor needs a name or user_id")
        out.append({"user_id": str(uid) if uid else None, "name": name,
                    "roles": [str(r)[:64] for r in (c.get("roles") or [])][:20],
                    "ledger_contribution_ids": [str(x) for x in (c.get("ledger_contribution_ids") or [])][:200]})
    return out


def register(db: Session, owner_id: str, kind: str, title: str, sha256_hex: str, license: str,
             contributors: list[dict] | None, meta: dict | None = None, description: str = "",
             visibility: str = "private", group_id: str | None = None, license_text: str | None = None) -> IPRecord:
    meta = dict(meta or {})
    description = description or str(meta.pop("description", "") or "")
    visibility = meta.pop("visibility", None) or visibility
    group_id = meta.pop("group_id", None) or group_id
    license_text = meta.pop("license_text", None) or license_text
    sha256_hex = (sha256_hex or "").lower()
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}")
    if not title.strip():
        raise ValueError("title is required")
    if not HEX64.match(sha256_hex):
        raise ValueError("sha256 must be 64 hex characters")
    lic = normalize_license(license)
    if lic == "custom" and not (license_text or "").strip():
        raise ValueError("custom license needs license_text")
    if visibility not in VISIBILITY:
        raise ValueError("visibility must be private, group or public")
    if visibility == "group" and (not group_id or not is_member(db, group_id, owner_id)):
        raise PermissionError("group visibility needs a group you belong to")
    if "vault_entry_ids" in meta:
        meta["vault_entry_ids"] = own_vault_entry_ids(db, owner_id, meta["vault_entry_ids"])
    rec = IPRecord(owner_id=owner_id, kind=kind, title=title.strip()[:300], description=description[:20000],
                   sha256=sha256_hex, license=lic, license_text=license_text if lic == "custom" else None,
                   contributors=normalize_contributors(contributors), visibility=visibility,
                   group_id=group_id, meta=meta)
    db.add(rec)
    db.flush()
    try:
        from agora.modules.seal import api as seal_api

        rec.seal_id = seal_api.seal_hash(db, owner_id, sha256_hex, f"ip_{kind}", {"ipregistry_record_id": rec.id})["seal_id"]
    except ImportError:
        rec.seal_id = None
    db.flush()
    events.publish(db, "ipregistry.registered", {"record_id": rec.id, "owner_id": owner_id, "kind": kind,
                                                 "visibility": visibility, "seal_id": rec.seal_id})
    return rec


def can_view(db: Session, rec: IPRecord, user_id: str | None) -> bool:
    if rec.visibility == "public":
        return True
    if user_id is None:
        return False
    if user_id == rec.owner_id or any(c.get("user_id") == user_id for c in rec.contributors or []):
        return True
    return rec.visibility == "group" and bool(rec.group_id) and is_member(db, rec.group_id, user_id)  # type: ignore[arg-type]


def own_vault_entry_ids(db: Session, user_id: str, entry_ids: list | None) -> list[str]:
    """The ids, checked: every vault entry cited as evidence must belong to `user_id`. A share (view-only) does not
    count. Unknown and foreign ids give the same error, so nothing about another user's entry is revealed."""
    ids = list(dict.fromkeys(str(i) for i in entry_ids or []))[:200]
    if not ids:
        return []
    try:
        from agora.modules.vault import api as vault_api
    except ImportError:
        return []
    if any(vault_api.entry_owner_id(db, i) != user_id for i in ids):
        raise PermissionError("vault_entry_ids must be your own vault entries")
    return ids


def ledger_visible_to(db: Session, entries: list[dict], user_id: str | None) -> list[dict]:
    """Only ledger entries of groups `user_id` (the item's creator) belongs to: a subject id is not a permission."""
    ok: dict[str, bool] = {}
    out = []
    for e in entries:
        gid = e.get("group_id")
        if gid and user_id and ok.setdefault(gid, is_member(db, gid, user_id)):
            out.append(e)
    return out


def ledger_entries(db: Session, rec: IPRecord) -> list[dict]:
    subject_id = (rec.meta or {}).get("ledger_subject_id")
    if not subject_id:
        return []
    try:
        from agora.modules.ledger import api as ledger_api

        entries = ledger_api.contributions_for(db, (rec.meta or {}).get("ledger_subject_kind", "project"), subject_id)
    except Exception:  # noqa: BLE001 - ledger missing or failing: record still valid
        return []
    entries = ledger_visible_to(db, entries, rec.owner_id)
    wanted = {i for c in rec.contributors or [] for i in c.get("ledger_contribution_ids") or []}
    return [e for e in entries if not wanted or e.get("id") in wanted]


def _seal(db: Session, rec: IPRecord) -> dict | None:
    if not rec.seal_id:
        return None
    try:
        from agora.modules.seal import api as seal_api
    except ImportError:
        return None
    return seal_api.get_seal(db, rec.seal_id)


def to_dict(db: Session, rec: IPRecord, include_ledger: bool = False) -> dict:
    seal = _seal(db, rec)
    d = {"id": rec.id, "owner_id": rec.owner_id, "kind": rec.kind, "title": rec.title, "description": rec.description,
         "sha256": rec.sha256, "seal_id": rec.seal_id, "timestamp": seal["timestamp"] if seal else None,
         "license": rec.license, "license_name": LICENSES[rec.license], "license_text": rec.license_text,
         "contributors": rec.contributors or [], "visibility": rec.visibility, "group_id": rec.group_id,
         "created_at": rec.created_at.isoformat(), "statement": STATEMENT}
    if include_ledger:
        d["ledger_contributions"] = ledger_entries(db, rec)
    return d


def export_bundle(db: Session, rec: IPRecord) -> dict:
    proof = None
    if rec.seal_id:
        try:
            from agora.modules.seal import api as seal_api

            proof = seal_api.proof_bundle(db, rec.seal_id)
        except ImportError:
            proof = None
    return {
        "format": "agora-ip-record/v1",
        "exported_at": utcnow().isoformat(),
        "statement": STATEMENT,
        "purpose": "Prepared for review by a patent attorney or other adviser. Agora does not file anything.",
        "record": to_dict(db, rec, include_ledger=True),
        "proof": proof,
        "how_to_verify": "Compute SHA-256 of the original file and compare with record.sha256; then verify the "
                         "proof bundle offline with Agora's seal verify.py (standard library only).",
    }
