from __future__ import annotations

from sqlalchemy import Boolean, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class SSKey(Base, IdMixin, TimestampMixin):
    """A user's registered Ed25519 public key (base64 of the 32 raw bytes). The private key never reaches Agora."""

    __tablename__ = "signedskills_keys"
    user_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    public_key: Mapped[str] = mapped_column(String(128))


class SSSkill(Base, IdMixin, TimestampMixin):
    __tablename__ = "signedskills_skills"
    author_id: Mapped[str] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(120), index=True)


class SSVersion(Base, IdMixin, TimestampMixin):
    __tablename__ = "signedskills_versions"
    __table_args__ = (UniqueConstraint("skill_id", "version"),)
    skill_id: Mapped[str] = mapped_column(ForeignKey("signedskills_skills.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    description: Mapped[str] = mapped_column(String(2000), default="")
    content: Mapped[dict] = mapped_column(JSONType)  # canonical package: name, version, description, instructions, tools, tests
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    # draft | published | revoked
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)
    scan: Mapped[dict] = mapped_column(JSONType, default=dict)
    test_results: Mapped[dict | None] = mapped_column(JSONType, nullable=True)
    tests_passed: Mapped[bool] = mapped_column(Boolean, default=False)


class SSSignature(Base, IdMixin, TimestampMixin):
    __tablename__ = "signedskills_signatures"
    __table_args__ = (UniqueConstraint("version_id", "signer_id", "kind"),)
    version_id: Mapped[str] = mapped_column(String(64), index=True)
    signer_id: Mapped[str] = mapped_column(String(64), index=True)  # "agora" for the countersignature
    kind: Mapped[str] = mapped_column(String(16))  # author | endorse | agora
    signature: Mapped[str] = mapped_column(Text)
    public_key: Mapped[str] = mapped_column(String(128))


class SSInstall(Base, IdMixin, TimestampMixin):
    __tablename__ = "signedskills_installs"
    version_id: Mapped[str] = mapped_column(String(64), index=True)
    target_kind: Mapped[str] = mapped_column(String(16))  # group | personal
    target_id: Mapped[str] = mapped_column(String(64), index=True)
    installed_by: Mapped[str] = mapped_column(String(64), index=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class SSRevocation(Base, IdMixin, TimestampMixin):
    __tablename__ = "signedskills_revocations"
    version_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    revoked_by: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(String(1000), default="")
