from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Integer, String, Text, UniqueConstraint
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
