from __future__ import annotations

from sqlalchemy import String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class IPRecord(Base, IdMixin, TimestampMixin):
    __tablename__ = "ipregistry_records"

    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # idea | dataset | code | result
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text, default="")
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    seal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    license: Mapped[str] = mapped_column(String(32))  # CC-BY-4.0 | CC0-1.0 | MIT | Apache-2.0 | custom
    license_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    # [{"user_id": str|None, "name": str, "roles": [str], "ledger_contribution_ids": [str]}]
    contributors: Mapped[list] = mapped_column(JSONType, default=list)
    visibility: Mapped[str] = mapped_column(String(16), default="private", index=True)  # private | group | public
    group_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    meta: Mapped[dict] = mapped_column(JSONType, default=dict)


class IPTitle(Base, IdMixin, TimestampMixin):
    """Title layer: one page per dataset, model, analysis or piece of code. Records claims; settles nothing."""

    __tablename__ = "ipregistry_titles"

    created_by: Mapped[str] = mapped_column(String(64), index=True)
    item_kind: Mapped[str] = mapped_column(String(16))  # dataset | model | code | analysis
    title: Mapped[str] = mapped_column(String(300))
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    seal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    group_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    # [{"user_id": str|None, "name": str, "share_bps": int, "basis": str}]
    owners: Mapped[list] = mapped_column(JSONType, default=list)
    ownership_basis: Mapped[str] = mapped_column(Text, default="")
    cosigned_by: Mapped[list] = mapped_column(JSONType, default=list)  # user ids
    status: Mapped[str] = mapped_column(String(16), default="asserted")  # asserted | confirmed | disputed
    dispute_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    meta: Mapped[dict] = mapped_column(JSONType, default=dict)


class IPEdge(Base, IdMixin, TimestampMixin):
    """Provenance: `title_id` was derived from `parent_title_id` or an external source."""

    __tablename__ = "ipregistry_edges"

    title_id: Mapped[str] = mapped_column(String(64), index=True)
    parent_title_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    external: Mapped[dict | None] = mapped_column(JSONType, nullable=True)  # {"name", "url", "kind"}
    licence: Mapped[str | None] = mapped_column(String(64), nullable=True)  # licence key for external sources
    evidence: Mapped[list] = mapped_column(JSONType, default=list)  # references (urls, seal ids, hashes)
    consent_ref: Mapped[str | None] = mapped_column(String(300), nullable=True)
    added_by: Mapped[str] = mapped_column(String(64))


class IPTerms(Base, IdMixin, TimestampMixin):
    """Terms layer: a versioned licence attached to a title. Only one is active per title."""

    __tablename__ = "ipregistry_terms"

    title_id: Mapped[str] = mapped_column(String(64), index=True)
    version: Mapped[int] = mapped_column(default=1)
    licence_key: Mapped[str] = mapped_column(String(32))
    properties: Mapped[dict] = mapped_column(JSONType, default=dict)
    custom_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    terms_sha256: Mapped[str] = mapped_column(String(64))
    seal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    attached_by: Mapped[str] = mapped_column(String(64))
    active: Mapped[bool] = mapped_column(default=True, index=True)


class IPEvent(Base, IdMixin, TimestampMixin):
    """Registry events on a title (created, cosigned, terms, edges, transfers, disputes). Metadata only."""

    __tablename__ = "ipregistry_events"

    title_id: Mapped[str] = mapped_column(String(64), index=True)
    kind: Mapped[str] = mapped_column(String(32))
    actor_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    data: Mapped[dict] = mapped_column(JSONType, default=dict)
