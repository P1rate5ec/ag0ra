"""Vault logic. Never decrypts anything: content and keys arrive encrypted from clients."""
from __future__ import annotations

import base64
import binascii
import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.ids import new_id, utcnow
from agora.core.notify import notify

from . import keys
from .models import VaultAccess, VaultEntry, VaultKey, VaultShare

HEX64 = re.compile(r"^[0-9a-f]{64}$")
MAX_CIPHERTEXT_B64 = 14_000_000  # ~10 MB of ciphertext
MAX_SHARE_DAYS = 90
COMMIT_V2 = "hmac-sha256-salted/v2"  # keyed, salted commitment: no dictionary test without the secret salt
COMMIT_LEGACY = "sha256"  # unkeyed SHA-256 of the plaintext: still accepted from older clients, flagged legacy
COMMIT_ALGS = (COMMIT_V2, COMMIT_LEGACY)


def aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _is_connected(db: Session, a: str, b: str) -> bool:
    try:
        from agora.modules.requests import api as requests_api
    except Exception:  # noqa: BLE001 - module missing: fail closed
        return False
    return bool(requests_api.are_connected(db, a, b))


def _is_blocked(db: Session, a: str, b: str) -> bool:
    try:
        from agora.modules.moderation import api as moderation_api
    except Exception:  # noqa: BLE001
        return False
    return bool(moderation_api.is_blocked(db, a, b))


def can_see_key(db: Session, viewer: str, owner: str) -> bool:
    return viewer == owner or (_is_connected(db, viewer, owner) and not _is_blocked(db, viewer, owner))


def set_key(db: Session, user_id: str, public_key: str, expected_fingerprint: str | None = None,
            recent_auth: bool = False) -> VaultKey:
    """See keys.set_key (first registration, or a guarded, announced replacement)."""
    return keys.set_key(db, user_id, public_key, expected_fingerprint, recent_auth)[0]


def get_key(db: Session, user_id: str) -> VaultKey | None:
    return keys.get_key(db, user_id)


def _check_envelope(env: dict) -> None:
    if not isinstance(env, dict) or env.get("v") != 1 or not all(isinstance(env.get(k), str) for k in ("epk", "nonce", "ct")):
        raise ValueError("wrapped key must be an agora-vault/v1 envelope {v, epk, nonce, ct}")


def _check_b64(s: str, field: str) -> None:
    try:
        base64.b64decode(s, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError(f"{field} must be base64") from exc


def create_entry(db: Session, owner_id: str, ciphertext: str, nonce: str, owner_wrapped_key: dict, sha256: str,
                 kind: str = "idea", encrypted_meta: dict | None = None,
                 commit_alg: str = COMMIT_LEGACY) -> VaultEntry:
    """`sha256` is the client's content commitment (see commit_alg). The server cannot check it either way."""
    sha256 = sha256.lower()
    if not HEX64.match(sha256):
        raise ValueError("sha256 must be 64 hex characters")
    if commit_alg not in COMMIT_ALGS:
        raise ValueError(f"commit_alg must be one of {', '.join(COMMIT_ALGS)}")
    if commit_alg == COMMIT_V2 and not (isinstance(encrypted_meta, dict) and encrypted_meta.get("ct")):
        raise ValueError("a salted commitment needs encrypted_meta (the salt is kept inside it)")
    if len(ciphertext) > MAX_CIPHERTEXT_B64:
        raise ValueError("entry too large")
    _check_b64(ciphertext, "ciphertext")
    _check_b64(nonce, "nonce")
    _check_envelope(owner_wrapped_key)
    entry = VaultEntry(owner_id=owner_id, kind=kind[:32], ciphertext=ciphertext, nonce=nonce,
                       owner_wrapped_key=owner_wrapped_key, encrypted_meta=encrypted_meta, sha256=sha256,
                       commit_alg=commit_alg)
    db.add(entry)
    db.flush()
    try:
        from agora.modules.seal import api as seal_api

        entry.seal_id = seal_api.seal_hash(db, owner_id, sha256, "vault_entry",
                                          {"vault_entry_id": entry.id, "commit_alg": commit_alg})["seal_id"]
    except ImportError:
        entry.seal_id = None
    db.flush()
    events.publish(db, "vault.entry_created", {"entry_id": entry.id, "owner_id": owner_id, "seal_id": entry.seal_id})
    return entry


def entry_dict(db: Session, e: VaultEntry, include_content: bool = True) -> dict:
    d = {"id": e.id, "kind": e.kind, "sha256": e.sha256, **commit_info(e), "seal_id": e.seal_id, "created_at": e.created_at.isoformat(),
         "encrypted_meta": e.encrypted_meta, "timestamp": None}
    if e.seal_id:
        try:
            from agora.modules.seal import api as seal_api

            s = seal_api.get_seal(db, e.seal_id)
            d["timestamp"] = s["timestamp"] if s else None
        except ImportError:
            pass
    if include_content:
        d.update({"ciphertext": e.ciphertext, "nonce": e.nonce, "owner_wrapped_key": e.owner_wrapped_key})
    return d


def commit_info(e: VaultEntry) -> dict:
    alg = e.commit_alg or COMMIT_LEGACY
    return {"commit_alg": alg, "commitment_legacy": alg != COMMIT_V2}


def delete_entry(db: Session, e: VaultEntry) -> None:
    for s in db.execute(select(VaultShare).where(VaultShare.entry_id == e.id)).scalars():
        db.delete(s)
    # The seal (commitment + timestamp) stays as evidence. For a v2 entry the commitment is keyed with a salt that
    # existed only inside this entry's encrypted_meta, so once the entry is gone nobody can test guesses against it.
    # A legacy ("sha256") seal keeps its unkeyed hash: the append-only chain and external timestamps commit to it,
    # so it cannot be erased without destroying the evidence (docs/NEEDS_HUMAN.md, Kimi H3).
    db.delete(e)
    db.flush()


def create_share(db: Session, entry: VaultEntry, recipient_id: str, wrapped_key: dict,
                 expires_at: datetime | None, expires_in_hours: int | None,
                 recipient_fingerprint: str | None = None, acknowledge_key_change: bool = False) -> VaultShare:
    if recipient_id == entry.owner_id:
        raise ValueError("cannot share with yourself")
    if _is_blocked(db, entry.owner_id, recipient_id) or not _is_connected(db, entry.owner_id, recipient_id):
        raise PermissionError("you can only share with a connection")
    rkey = get_key(db, recipient_id)
    if rkey is None:
        raise ValueError("recipient has not registered a vault key")
    fp = keys.check_share_target(rkey, recipient_fingerprint, acknowledge_key_change)
    _check_envelope(wrapped_key)
    now = utcnow()
    exp = aware(expires_at) if expires_at else now + timedelta(hours=expires_in_hours or 72)
    if exp <= now or exp > now + timedelta(days=MAX_SHARE_DAYS):
        raise ValueError(f"expiry must be in the future and within {MAX_SHARE_DAYS} days")
    share = VaultShare(entry_id=entry.id, owner_id=entry.owner_id, recipient_id=recipient_id, wrapped_key=wrapped_key,
                       expires_at=exp, watermark_id=new_id("wm"), view_only=True, recipient_fingerprint=fp)
    db.add(share)
    db.flush()
    events.publish(db, "vault.shared", {"share_id": share.id, "entry_id": entry.id, "owner_id": entry.owner_id,
                                        "recipient_id": recipient_id})
    notify(db, recipient_id, "vault.shared", "An idea was shared with you",
           "View-only and expiring. Open it in the Idea Vault.", {"share_id": share.id})
    return share


def share_state(s: VaultShare, now: datetime | None = None) -> str:
    now = now or utcnow()
    if s.revoked_at:
        return "revoked"
    if aware(s.expires_at) <= now:  # type: ignore[operator]
        return "expired"
    return "active"


def share_dict(s: VaultShare) -> dict:
    return {"id": s.id, "entry_id": s.entry_id, "owner_id": s.owner_id, "recipient_id": s.recipient_id,
            "expires_at": aware(s.expires_at).isoformat(), "revoked_at": s.revoked_at.isoformat() if s.revoked_at else None,  # type: ignore[union-attr]
            "state": share_state(s), "view_only": s.view_only, "watermark_id": s.watermark_id,
            "recipient_fingerprint": s.recipient_fingerprint,
            # the recipient replaced the key this share was wrapped to: they may no longer be able to open it
            "recipient_key_changed": s.recipient_key_retired_at is not None}


def log_access(db: Session, entry_id: str, share_id: str | None, user_id: str, action: str) -> None:
    db.add(VaultAccess(entry_id=entry_id, share_id=share_id, user_id=user_id, action=action))
    db.flush()


def open_share(db: Session, share: VaultShare, user_id: str) -> dict:
    state = share_state(share)
    if state != "active" or _is_blocked(db, share.owner_id, user_id):
        log_access(db, share.entry_id, share.id, user_id, f"denied_{state if state != 'active' else 'blocked'}")
        raise PermissionError(f"share is {state if state != 'active' else 'unavailable'}")
    entry = db.get(VaultEntry, share.entry_id)
    if entry is None:
        raise LookupError("entry gone")
    log_access(db, entry.id, share.id, user_id, "view")
    return {"share_id": share.id, "entry_id": entry.id, "kind": entry.kind, "sha256": entry.sha256,
            **commit_info(entry), "seal_id": entry.seal_id, "ciphertext": entry.ciphertext, "nonce": entry.nonce,
            "encrypted_meta": entry.encrypted_meta, "wrapped_key": share.wrapped_key, "view_only": True,
            "watermark_id": share.watermark_id, "expires_at": aware(share.expires_at).isoformat(),  # type: ignore[union-attr]
            "recipient_fingerprint": share.recipient_fingerprint,
            "recipient_key_changed": share.recipient_key_retired_at is not None,
            "notice": "View-only, watermarked and expiring. Show the watermark id on every rendered page."}
