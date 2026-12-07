"""Functions other modules may call. See README.md."""
from __future__ import annotations

import hashlib
import hmac

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import service, timestamping
from .models import Seal
from .verify import verify_bundle as verify_bundle  # noqa: PLC0414 - re-export


def _out(db: Session, seal: Seal) -> dict:
    return service.to_dict(db, seal)


def seal_payload(db: Session, owner_id: str, payload: bytes, kind: str, meta: dict | None = None,
                 store_ciphertext: bool = False, release_policy: dict | None = None) -> dict:
    """Fingerprint `payload` (SHA-256), optionally store it server-encrypted (NOT end-to-end), timestamp it."""
    return _out(db, service.seal_payload(db, owner_id, payload, kind, meta, store_ciphertext, release_policy))


def seal_hash(db: Session, owner_id: str, sha256_hex: str, kind: str, meta: dict | None = None,
              release_policy: dict | None = None) -> dict:
    """Hash-only seal: the content never reaches the server."""
    return _out(db, service.seal_hash(db, owner_id, sha256_hex, kind, meta, release_policy))


def get_seal(db: Session, seal_id: str) -> dict | None:
    seal = db.get(Seal, seal_id)
    return _out(db, seal) if seal else None


def verify_payload(db: Session, seal_id: str, payload: bytes) -> bool:
    seal = db.get(Seal, seal_id)
    return bool(seal) and hmac.compare_digest(hashlib.sha256(payload).hexdigest(), seal.sha256)  # type: ignore[union-attr]


def verify_hash(db: Session, seal_id: str, sha256_hex: str) -> bool:
    seal = db.get(Seal, seal_id)
    return bool(seal) and hmac.compare_digest(sha256_hex.lower(), seal.sha256)  # type: ignore[union-attr]


def approve_release(db: Session, seal_id: str, user_id: str) -> dict:
    """Record `user_id`'s approval. Raises LookupError (no seal) or PermissionError (not an approver)."""
    seal = db.get(Seal, seal_id)
    if seal is None:
        raise LookupError("seal not found")
    return _out(db, service.approve(db, seal, user_id))


def is_released(db: Session, seal_id: str) -> bool:
    seal = db.get(Seal, seal_id)
    if seal is None:
        return False
    service.mark_if_released(db, seal)
    return service.is_released(seal)


def release_payload(db: Session, seal_id: str) -> bytes | None:
    """Plaintext of a server-encrypted seal once its release policy is met; else None.
    The caller is responsible for checking who may receive it."""
    seal = db.get(Seal, seal_id)
    if seal is None or not is_released(db, seal_id):
        return None
    return service.decrypt_payload(seal)


def owner_payload(db: Session, seal_id: str, user_id: str) -> bytes | None:
    """The owner can always read back their own server-encrypted payload."""
    seal = db.get(Seal, seal_id)
    if seal is None or seal.owner_id != user_id:
        return None
    return service.decrypt_payload(seal)


def proof_bundle(db: Session, seal_id: str) -> dict | None:
    seal = db.get(Seal, seal_id)
    return service.proof_bundle(db, seal) if seal else None


def verify_chain(db: Session) -> dict:
    return timestamping.verify_chain(db)


def upgrade_pending_proofs(db: Session, limit: int = 200) -> int:
    """Job function: run periodically (worker/cron) to complete pending external timestamps."""
    return service.upgrade_pending_proofs(db, limit)


def export_user_data(db: Session, user_id: str) -> dict:
    seals = db.execute(select(Seal).where(Seal.owner_id == user_id)).scalars().all()
    approvals = [s.id for s in db.execute(select(Seal)).scalars() if user_id in
                 ((s.release_policy or {}).get("approvers") or [])]
    return {"seals": [service.to_dict(db, s) for s in seals], "approver_on": approvals}


def delete_user_data(db: Session, user_id: str) -> int:
    """On account deletion: drop stored ciphertext/keys and meta, keep the hash + chain entry
    (a bare hash reveals nothing and the chain must stay append-only). Owner id becomes "deleted"."""
    n = 0
    for s in db.execute(select(Seal).where(Seal.owner_id == user_id)).scalars():
        s.ciphertext = s.nonce = s.wrapped_key = s.key_nonce = None
        s.meta = {}
        s.owner_id = "deleted"
        n += 1
    db.flush()
    return n


__all__ = [
    "approve_release",
    "delete_user_data",
    "export_user_data",
    "get_seal",
    "is_released",
    "owner_payload",
    "proof_bundle",
    "release_payload",
    "seal_hash",
    "seal_payload",
    "upgrade_pending_proofs",
    "verify_bundle",
    "verify_chain",
    "verify_hash",
    "verify_payload",
]
