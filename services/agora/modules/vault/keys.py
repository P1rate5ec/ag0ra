"""Vault identity keys: registration, guarded replacement, history, fingerprints, safety numbers, verification.

Replacing a key (audit H8) needs: the fingerprint of the key being replaced (`expected_fingerprint`, so nothing is
replaced silently or by accident), a sign-in within the last few minutes (core/auth.py is_recent_auth, the shared check), and it is never silent:
the member and every connection are notified, shares wrapped to the old key are marked, history is kept, and for
KEY_CHANGE_WARNING afterwards new shares to that member need the sharer's explicit acknowledgement.

Fingerprints and safety numbers are also computed on the client (web: lib/vault/fingerprint.ts) from the public key
the client actually wraps to; the server's copies are a convenience and cannot be the trust anchor.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.ids import utcnow
from agora.core.models import User
from agora.core.notify import notify

from .models import VaultKey, VaultKeyHistory, VaultKeyVerification, VaultRecoveryShare, VaultShare
from .protocol import b64d, is_valid_public_key

KEY_CHANGE_WARNING = timedelta(hours=72)
FP_PREFIX = b"agora-vault/v1|fingerprint"
SAFETY_PREFIX = "agora-vault/v1|safety"


class KeyConflict(Exception):
    """409: the key changed (or exists) and the client did not prove it knows which key it replaces."""


class ReauthRequired(Exception):
    """401: replacing a key needs a recent sign-in."""


def fingerprint(public_key_b64: str) -> str:
    """Lowercase hex SHA-256 of "agora-vault/v1|fingerprint" || raw 32-byte public key."""
    return hashlib.sha256(FP_PREFIX + b64d(public_key_b64)).hexdigest()


def safety_number(key_a: str, key_b: str) -> str:
    """12 groups of 5 digits, the same for both people: SHA-512 over the two fingerprints, sorted."""
    f1, f2 = sorted((fingerprint(key_a), fingerprint(key_b)))
    d = hashlib.sha512(f"{SAFETY_PREFIX}|{f1}|{f2}".encode()).digest()
    return " ".join(f"{int.from_bytes(d[i * 5:i * 5 + 5], 'big') % 100000:05d}" for i in range(12))


def get_key(db: Session, user_id: str) -> VaultKey | None:
    return db.execute(select(VaultKey).where(VaultKey.user_id == user_id)).scalar_one_or_none()


def recently_changed(k: VaultKey, now: datetime | None = None) -> bool:
    from .service import aware

    return bool(k.changed_at) and (now or utcnow()) - aware(k.changed_at) < KEY_CHANGE_WARNING  # type: ignore[operator]


def key_dict(k: VaultKey) -> dict:
    from .service import aware

    return {"user_id": k.user_id, "public_key": k.public_key, "alg": k.alg, "fingerprint": fingerprint(k.public_key),
            "changed_at": aware(k.changed_at).isoformat() if k.changed_at else None,  # type: ignore[union-attr]
            "recently_changed": recently_changed(k)}


def _active_history(db: Session, user_id: str) -> VaultKeyHistory | None:
    return db.execute(select(VaultKeyHistory).where(VaultKeyHistory.user_id == user_id,
                                                    VaultKeyHistory.retired_at.is_(None))).scalars().first()


def set_key(db: Session, user_id: str, public_key: str, expected_fingerprint: str | None = None,
            recent_auth: bool = False) -> tuple[VaultKey, bool]:
    """Register the first key, or replace the current one under the H8 rules. Returns (row, replaced)."""
    if not is_valid_public_key(public_key):
        raise ValueError("public_key must be base64 of a 32-byte X25519 public key")
    row = get_key(db, user_id)
    new_fp = fingerprint(public_key)
    if row is None:
        row = VaultKey(user_id=user_id, public_key=public_key)
        db.add(row)
        db.add(VaultKeyHistory(user_id=user_id, public_key=public_key, fingerprint=new_fp))
        db.flush()
        return row, False
    if row.public_key == public_key:
        return row, False  # registering the same key again (another device, a restore) changes nothing
    old_fp = fingerprint(row.public_key)
    if (expected_fingerprint or "").lower() != old_fp:
        raise KeyConflict("You already have a vault key. To replace it, confirm the fingerprint of the key you are "
                          "replacing (expected_fingerprint). Entries wrapped to the old key cannot be opened with "
                          "the new one, and your connections will be told your key changed.")
    if not recent_auth:
        raise ReauthRequired()
    now = utcnow()
    hist = _active_history(db, user_id)
    if hist is None:  # keys registered before history existed
        db.add(VaultKeyHistory(user_id=user_id, public_key=row.public_key, fingerprint=old_fp,
                               created_at=row.created_at, retired_at=now))
    else:
        hist.retired_at = now
    db.add(VaultKeyHistory(user_id=user_id, public_key=public_key, fingerprint=new_fp, created_at=now))
    row.public_key, row.changed_at = public_key, now
    for s in db.execute(select(VaultShare).where(VaultShare.recipient_id == user_id, VaultShare.revoked_at.is_(None),
                                                 VaultShare.recipient_key_retired_at.is_(None))).scalars():
        s.recipient_key_retired_at = now
    db.flush()
    _announce(db, user_id, old_fp, new_fp)
    return row, True


def _name(db: Session, user_id: str) -> str:
    u = db.get(User, user_id)
    return (u.display_name if u else "") or "A connection"


def _connections(db: Session, user_id: str) -> list[str]:
    try:
        from agora.modules.requests import api as requests_api
    except ImportError:
        return []
    from .service import _is_blocked

    return [c for c in requests_api.connections_of(db, user_id) if c != user_id and not _is_blocked(db, user_id, c)]


def _announce(db: Session, user_id: str, old_fp: str, new_fp: str) -> None:
    short = " ".join(new_fp[i:i + 4] for i in range(0, 16, 4))
    notify(db, user_id, "security.vault_key_changed", "Your vault key was replaced",
           f"A new vault key (fingerprint {short}…) was registered for your account. If this was not you, change "
           "your password, sign out other sessions and tell your connections not to share with the new key.",
           {"fingerprint": new_fp, "previous_fingerprint": old_fp})
    name = _name(db, user_id)
    for cid in _connections(db, user_id):
        notify(db, cid, "vault.contact_key_changed", f"{name}'s vault key changed",
               "Before you share anything new with them, compare safety numbers in the Idea Vault "
               "(by call or in person).", {"user_id": user_id, "fingerprint": new_fp})
    owners = {s.owner_id for s in db.execute(select(VaultRecoveryShare)
                                             .where(VaultRecoveryShare.contact_id == user_id)).scalars()}
    for oid in owners:
        notify(db, oid, "security.vault_recovery_contact_key_changed", f"{name} changed their vault key",
               "They hold one of your recovery shares, wrapped to their old key. If they no longer have it, "
               "choose your trusted contacts again in Settings > Vault recovery.", {"contact_id": user_id})
    events.publish(db, "vault.key_changed", {"user_id": user_id, "fingerprint": new_fp,
                                             "previous_fingerprint": old_fp})


def history(db: Session, user_id: str) -> list[dict]:
    from .service import aware

    rows = db.execute(select(VaultKeyHistory).where(VaultKeyHistory.user_id == user_id)
                      .order_by(VaultKeyHistory.created_at)).scalars()
    return [{"fingerprint": h.fingerprint, "public_key": h.public_key, "created_at": aware(h.created_at).isoformat(),  # type: ignore[union-attr]
             "retired_at": aware(h.retired_at).isoformat() if h.retired_at else None} for h in rows]  # type: ignore[union-attr]


def _verification(db: Session, viewer: str, subject: str) -> VaultKeyVerification | None:
    return db.execute(select(VaultKeyVerification).where(VaultKeyVerification.viewer_id == viewer,
                                                         VaultKeyVerification.subject_id == subject)).scalar_one_or_none()


def fingerprint_info(db: Session, viewer: str, k: VaultKey) -> dict:
    """Key fingerprint plus what `viewer` verified: status verified | unverified | changed."""
    from .service import aware

    fp = fingerprint(k.public_key)
    v = _verification(db, viewer, k.user_id) if viewer != k.user_id else None
    status = "unverified" if v is None else ("verified" if v.fingerprint == fp else "changed")
    return {**key_dict(k), "verified_fingerprint": v.fingerprint if v else None,
            "verified_at": aware(v.updated_at).isoformat() if v else None, "status": status}  # type: ignore[union-attr]


def verify(db: Session, viewer: str, k: VaultKey, fp: str) -> dict:
    if fp.lower() != fingerprint(k.public_key):
        raise KeyConflict("that fingerprint is not this member's current key")
    v = _verification(db, viewer, k.user_id)
    if v is None:
        db.add(VaultKeyVerification(viewer_id=viewer, subject_id=k.user_id, fingerprint=fp.lower()))
    else:
        v.fingerprint, v.updated_at = fp.lower(), utcnow()
    db.flush()
    return fingerprint_info(db, viewer, k)


def unverify(db: Session, viewer: str, subject: str) -> None:
    v = _verification(db, viewer, subject)
    if v is not None:
        db.delete(v)
        db.flush()


def check_share_target(k: VaultKey, recipient_fingerprint: str | None, acknowledge_key_change: bool) -> str:
    """Called before a share is stored. Returns the recipient's current fingerprint."""
    fp = fingerprint(k.public_key)
    if recipient_fingerprint and recipient_fingerprint.lower() != fp:
        raise KeyConflict("the recipient's vault key changed after you loaded it; reload and compare safety numbers")
    if recently_changed(k) and not acknowledge_key_change:
        raise KeyConflict("the recipient's vault key changed recently; compare safety numbers with them, then "
                          "confirm (acknowledge_key_change) to share")
    return fp


def export_user_data(db: Session, user_id: str) -> dict:
    mine = db.execute(select(VaultKeyVerification).where(VaultKeyVerification.viewer_id == user_id)).scalars()
    return {"key_history": history(db, user_id),
            "verified_keys": [{"user_id": v.subject_id, "fingerprint": v.fingerprint} for v in mine]}


def delete_user_data(db: Session, user_id: str) -> None:
    for h in db.execute(select(VaultKeyHistory).where(VaultKeyHistory.user_id == user_id)).scalars():
        db.delete(h)
    for v in db.execute(select(VaultKeyVerification).where((VaultKeyVerification.viewer_id == user_id)
                                                           | (VaultKeyVerification.subject_id == user_id))).scalars():
        db.delete(v)
    db.flush()
