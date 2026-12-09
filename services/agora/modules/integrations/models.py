from __future__ import annotations

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy import Boolean, DateTime, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class IntegrationWork(Base, IdMixin, TimestampMixin):
    __tablename__ = "integrations_works"
    __table_args__ = (UniqueConstraint("user_id", "source", "external_id", name="uq_integrations_work"),)

    user_id: Mapped[str] = mapped_column(String(64), index=True)
    source: Mapped[str] = mapped_column(String(32), index=True)
    external_id: Mapped[str] = mapped_column(String(300))
    doi: Mapped[str | None] = mapped_column(String(300), index=True)
    title: Mapped[str] = mapped_column(Text, default="")
    abstract: Mapped[str] = mapped_column(Text, default="")
    year: Mapped[int | None] = mapped_column(Integer)
    topics: Mapped[list] = mapped_column(JSONType, default=list)  # [{"name", "field"}]
    coauthor_keys: Mapped[list] = mapped_column(JSONType, default=list)  # OpenAlex author ids / ORCIDs
    references: Mapped[list] = mapped_column(JSONType, default=list)  # cited DOIs / OpenAlex work ids (when the source gives them)
    cited_by_count: Mapped[int] = mapped_column(Integer, default=0)
    url: Mapped[str | None] = mapped_column(String(1000))
    # True unless the work came from a verified source (orcid/openalex) whose account is the member's signed-in ORCID
    # iD. Copied from the connection at every sync. Fails closed: a row written without it counts as unverified.
    unverified: Mapped[bool] = mapped_column(Boolean, default=True, server_default=sa.true())


class IntegrationConnection(Base, IdMixin, TimestampMixin):
    __tablename__ = "integrations_connections"
    __table_args__ = (UniqueConstraint("user_id", "source", name="uq_integrations_connection"),)

    user_id: Mapped[str] = mapped_column(String(64), index=True)
    source: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), default="connected")  # connected | error
    account_id: Mapped[str] = mapped_column(String(500), default="")
    consent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_sync: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str] = mapped_column(String(300), default="")
    # Same meaning as on works. display_name: the author name shown on the picked OpenAlex page (untrusted text).
    unverified: Mapped[bool] = mapped_column(Boolean, default=True, server_default=sa.true())
    display_name: Mapped[str] = mapped_column(String(200), default="", server_default="")
    # The ORCID iD tied to a claimed identity: the iD itself, or the one OpenAlex lists for a picked author page
    # (None when unknown). A member who signs in with / verifies that iD removes the claim (verified ownership wins).
    linked_orcid: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)


# One unverified identity (ORCID or OpenAlex) connection per member, enforced by the database so two concurrent
# claims cannot both pass the service's check (partial unique index; same SQL on SQLite and Postgres).
CLAIM_WHERE = sa.text("unverified AND source IN ('orcid', 'openalex')")
Index("uq_integrations_one_claim", IntegrationConnection.user_id, unique=True,
      sqlite_where=CLAIM_WHERE, postgresql_where=CLAIM_WHERE)


class SyncQuota(Base, IdMixin, TimestampMixin):
    """Syncs per member per UTC day (limits.SYNCS_PER_DAY). Deleted with the member's integrations data."""
    __tablename__ = "integrations_sync_quota"
    __table_args__ = (UniqueConstraint("user_id", name="uq_integrations_sync_quota"),)

    user_id: Mapped[str] = mapped_column(String(64))
    day: Mapped[str] = mapped_column(String(10))
    syncs: Mapped[int] = mapped_column(Integer, default=0)
