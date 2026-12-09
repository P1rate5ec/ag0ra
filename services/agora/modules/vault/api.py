"""Functions other modules may call."""
from __future__ import annotations

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from . import keys, recovery, service
from .models import VaultAccess, VaultEntry, VaultKey, VaultShare


def public_key(db: Session, user_id: str) -> str | None:
    k = service.get_key(db, user_id)
    return k.public_key if k else None


def key_fingerprint(db: Session, user_id: str) -> str | None:
    """Fingerprint of a member's current vault key (hex SHA-256, see keys.fingerprint)."""
    k = service.get_key(db, user_id)
    return keys.fingerprint(k.public_key) if k else None


def entry_seal_id(db: Session, entry_id: str) -> str | None:
    e = db.get(VaultEntry, entry_id)
    return e.seal_id if e else None


def entry_owner_id(db: Session, entry_id: str) -> str | None:
    """Owner of an entry (None if unknown). Callers must not reveal anything about an entry to anyone else."""
    e = db.get(VaultEntry, entry_id)
    return e.owner_id if e else None


def export_user_data(db: Session, user_id: str) -> dict:
    """Ciphertext is exported as-is: only the user's own client can decrypt it."""
    entries = db.execute(select(VaultEntry).where(VaultEntry.owner_id == user_id)).scalars()
    shares = db.execute(select(VaultShare).where(or_(VaultShare.owner_id == user_id,
                                                     VaultShare.recipient_id == user_id))).scalars()
    access = db.execute(select(VaultAccess).where(VaultAccess.user_id == user_id)).scalars()
    return {"public_key": public_key(db, user_id),
            "entries": [service.entry_dict(db, e) for e in entries],
            "shares": [service.share_dict(s) for s in shares],
            "my_access_log": [{"entry_id": a.entry_id, "action": a.action, "at": a.at.isoformat()} for a in access],
            "recovery": recovery.export_user_data(db, user_id), **keys.export_user_data(db, user_id)}


def delete_user_data(db: Session, user_id: str) -> None:
    recovery.delete_user_data(db, user_id)
    keys.delete_user_data(db, user_id)
    for e in db.execute(select(VaultEntry).where(VaultEntry.owner_id == user_id)).scalars():
        service.delete_entry(db, e)
    for s in db.execute(select(VaultShare).where(VaultShare.recipient_id == user_id)).scalars():
        db.delete(s)
    for k in db.execute(select(VaultKey).where(VaultKey.user_id == user_id)).scalars():
        db.delete(k)
    db.flush()


def has_recovery_backup(db: Session, user_id: str) -> bool:
    """True when the user saved a recovery-key backup of their vault key (for account security checklists)."""
    return recovery.get_backup(db, user_id) is not None
