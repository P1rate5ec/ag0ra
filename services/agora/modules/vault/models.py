"""Vault tables. The server holds only ciphertext, wrapped keys and client-supplied hashes."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin
from agora.core.ids import utcnow


class VaultKey(Base, IdMixin, TimestampMixin):
    __tablename__ = "vault_keys"

    user_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    public_key: Mapped[str] = mapped_column(String(64))  # base64 X25519 public key
    alg: Mapped[str] = mapped_column(String(64), default="x25519-hkdf-sha256-aes256gcm")
    # set when the key replaced an earlier one (None for a first key); drives the "recently changed" warning
    changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class VaultKeyHistory(Base, IdMixin):
    """Every public key a member has registered. The current key has retired_at = None."""
    __tablename__ = "vault_key_history"

    user_id: Mapped[str] = mapped_column(String(64), index=True)
    public_key: Mapped[str] = mapped_column(String(64))
    fingerprint: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class VaultKeyVerification(Base, IdMixin, TimestampMixin):
    """The fingerprint `viewer_id` last compared out of band for `subject_id`'s key."""
    __tablename__ = "vault_key_verifications"
    __table_args__ = (UniqueConstraint("viewer_id", "subject_id", name="uq_vault_key_verifications_pair"),)

    viewer_id: Mapped[str] = mapped_column(String(64), index=True)
    subject_id: Mapped[str] = mapped_column(String(64), index=True)
    fingerprint: Mapped[str] = mapped_column(String(64))


class VaultEntry(Base, IdMixin, TimestampMixin):
    __tablename__ = "vault_entries"

    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    kind: Mapped[str] = mapped_column(String(32), default="idea")  # idea | data | draft | other
    ciphertext: Mapped[str] = mapped_column(Text)  # base64 AES-256-GCM ciphertext
    nonce: Mapped[str] = mapped_column(String(32))
    owner_wrapped_key: Mapped[dict] = mapped_column(JSONType)
    encrypted_meta: Mapped[dict | None] = mapped_column(JSONType, nullable=True)  # e.g. encrypted title
    # The content commitment (column name kept for compatibility). Its meaning depends on commit_alg:
    # "hmac-sha256-salted/v2" = HMAC-SHA256(key=random salt kept only inside encrypted_meta, plaintext) (Kimi H3);
    # "sha256" = legacy unkeyed SHA-256(plaintext), dictionary-testable for guessable content. See README.
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    commit_alg: Mapped[str] = mapped_column(String(40), default="sha256", server_default="sha256")
    seal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)


class VaultShare(Base, IdMixin, TimestampMixin):
    __tablename__ = "vault_shares"

    entry_id: Mapped[str] = mapped_column(String(64), index=True)
    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    recipient_id: Mapped[str] = mapped_column(String(64), index=True)
    wrapped_key: Mapped[dict] = mapped_column(JSONType)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    watermark_id: Mapped[str] = mapped_column(String(64), index=True)
    view_only: Mapped[bool] = mapped_column(Boolean, default=True)
    recipient_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)  # key it was wrapped to
    recipient_key_retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class VaultAccess(Base, IdMixin):
    __tablename__ = "vault_access_log"

    entry_id: Mapped[str] = mapped_column(String(64), index=True)
    share_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    action: Mapped[str] = mapped_column(String(32))  # view | denied_expired | denied_revoked
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ---------- key recovery (see README "Key recovery"). The server never sees the recovery key or any share. ----------

class VaultBackup(Base, IdMixin, TimestampMixin):
    """Identity-key backup encrypted on the device under a key derived from the member's recovery key."""
    __tablename__ = "vault_backups"

    user_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    ciphertext: Mapped[str] = mapped_column(Text)  # base64 AES-256-GCM output
    nonce: Mapped[str] = mapped_column(String(32))
    key_check: Mapped[str] = mapped_column(String(64))  # base64 HMAC-SHA256 of a constant under a derived key


class VaultRecoverySet(Base, IdMixin, TimestampMixin):
    """A member's trusted contacts: threshold t of n Shamir shares of the recovery key."""
    __tablename__ = "vault_recovery_sets"

    owner_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    threshold: Mapped[int] = mapped_column(Integer)
    key_check: Mapped[str] = mapped_column(String(64))  # backup key_check the shares belong to


class VaultRecoveryShare(Base, IdMixin, TimestampMixin):
    __tablename__ = "vault_recovery_shares"

    set_id: Mapped[str] = mapped_column(String(64), index=True)
    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    contact_id: Mapped[str] = mapped_column(String(64), index=True)
    envelope: Mapped[dict] = mapped_column(JSONType)  # share wrapped to the contact's vault public key


class VaultRecoveryRequest(Base, IdMixin, TimestampMixin):
    __tablename__ = "vault_recovery_requests"

    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    set_id: Mapped[str] = mapped_column(String(64), index=True)
    threshold: Mapped[int] = mapped_column(Integer)
    temp_public_key: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | completed | cancelled | expired
    release_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class VaultRecoveryResponse(Base, IdMixin, TimestampMixin):
    """One contact's answer to a recovery request. `envelope` is the share re-wrapped to the temporary key."""
    __tablename__ = "vault_recovery_responses"

    request_id: Mapped[str] = mapped_column(String(64), index=True)
    contact_id: Mapped[str] = mapped_column(String(64), index=True)
    decision: Mapped[str] = mapped_column(String(16))  # approved | declined
    envelope: Mapped[dict | None] = mapped_column(JSONType, nullable=True)
