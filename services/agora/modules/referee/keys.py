"""Envelope encryption for referee secrets, with the keys outside the app database.

Per session: one key in the KeyService (`RefereeSession.key_ref`, an id, not key material). Per secret: a random
256-bit data key (DEK) encrypts the content with AES-256-GCM; the DEK is stored only wrapped by the session's key
(`RefereeSecret.wrapped_dek`). The database alone (or any backup, replica or WAL of it) therefore cannot decrypt.
Erasure destroys the session's key in the KeyService (cryptographic erasure) and also clears the columns.
Legacy sessions created before the key service carry `session_key` in the DB and are still readable/erasable.
"""
from __future__ import annotations

import base64
import os

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.crypto import KeyServiceError, get_key_service
from agora.core.errors import Conflict
from agora.core.ids import utcnow

from .models import RefereeSecret, RefereeSession


def _aad(session_id: str, side: str) -> bytes:
    return f"agora-referee/v1|{session_id}|{side}".encode()


def _dek_aad(session_id: str, side: str) -> bytes:
    return f"agora-referee/v1|{session_id}|{side}|dek".encode()


def new_session_key(s: RefereeSession) -> None:
    """Create the session's key in the KeyService (called once both sides agreed)."""
    s.key_ref = get_key_service().create_key()
    s.session_key = None
    s.key_destroyed_at = None


def encrypt(s: RefereeSession, side: str, data: bytes) -> tuple[str, str, str | None]:
    """(ciphertext b64, nonce b64, wrapped DEK or None for a legacy in-DB key)."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    if s.key_ref:
        dek = os.urandom(32)
        wrapped: str | None = get_key_service().wrap(s.key_ref, dek, _dek_aad(s.id, side))
    elif s.session_key:  # legacy session approved before the key service existed
        dek, wrapped = base64.b64decode(s.session_key), None
    else:
        raise Conflict("this session has no encryption key")
    nonce = os.urandom(12)
    ct = AESGCM(dek).encrypt(nonce, data, _aad(s.id, side))
    return base64.b64encode(ct).decode(), base64.b64encode(nonce).decode(), wrapped


def decrypt_row(key_ref: str | None, session_key: str | None, session_id: str, side: str, ciphertext: str | None,
                nonce: str | None, wrapped_dek: str | None) -> str:
    """Decrypt from raw column values (also used by tests on saved copies of rows)."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    if key_ref and wrapped_dek:
        dek = get_key_service().unwrap(key_ref, wrapped_dek, _dek_aad(session_id, side))
    elif session_key:
        dek = base64.b64decode(session_key)
    else:
        raise KeyServiceError("no key available")
    pt = AESGCM(dek).decrypt(base64.b64decode(nonce or ""), base64.b64decode(ciphertext or ""), _aad(session_id, side))
    return pt.decode("utf-8", errors="replace")


def decrypt(s: RefereeSession, sec: RefereeSecret) -> str:
    return decrypt_row(s.key_ref, s.session_key, s.id, sec.side, sec.ciphertext, sec.nonce, sec.wrapped_dek)


def destroy_session_key(s: RefereeSession) -> bool:
    """Destroy the session's key in the KeyService. True when gone (or legacy/no key); False when the key service
    failed (the session stays pending and `destroy_pending_keys` retries)."""
    s.session_key = None
    if not s.key_ref:
        return True
    if s.key_destroyed_at is not None:
        return True
    try:
        get_key_service().destroy(s.key_ref)
    except KeyServiceError:
        return False
    s.key_destroyed_at = utcnow()
    return True


def destroy_pending_keys(db: Session) -> int:
    """Job: retry key destruction for erased sessions whose key service call failed. Returns keys destroyed."""
    n = 0
    rows = db.execute(select(RefereeSession).where(RefereeSession.erased_at.is_not(None),
                                                   RefereeSession.key_ref.is_not(None),
                                                   RefereeSession.key_destroyed_at.is_(None))).scalars().all()
    for s in rows:
        if destroy_session_key(s):
            from .service import audit

            audit(db, s.id, "system", "key_destroyed", {"retry": True})
            n += 1
    db.flush()
    return n
