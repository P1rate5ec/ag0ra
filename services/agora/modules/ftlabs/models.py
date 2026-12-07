from __future__ import annotations

from sqlalchemy import Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class Lab(IdMixin, TimestampMixin, Base):
    __tablename__ = "ftlabs_labs"
    name: Mapped[str] = mapped_column(String(160))
    field: Mapped[str] = mapped_column(String(80), index=True)
    description: Mapped[str] = mapped_column(Text, default="")
    capacity: Mapped[int] = mapped_column(Integer, default=3)
    created_by: Mapped[str] = mapped_column(String(64))


class LabStaff(IdMixin, TimestampMixin, Base):
    __tablename__ = "ftlabs_staff"
    lab_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(120), default="expert")


class Engagement(IdMixin, TimestampMixin, Base):
    __tablename__ = "ftlabs_engagements"
    lab_id: Mapped[str] = mapped_column(String(64), index=True)
    group_id: Mapped[str] = mapped_column(String(64), index=True)
    requested_by: Mapped[str] = mapped_column(String(64))
    goal: Mapped[str] = mapped_column(Text)
    base_model: Mapped[str] = mapped_column(String(200))
    training_location: Mapped[str] = mapped_column(String(32), default="group_workspace")
    staff_ids: Mapped[list] = mapped_column(JSONType, default=list)
    milestones: Mapped[list] = mapped_column(JSONType, default=list)  # [{title, due, done}]
    acceptance_exam_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    acceptance_threshold: Mapped[float] = mapped_column(Float, default=0.0)
    price_minor: Mapped[int] = mapped_column(Integer, default=0)
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    deal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # requested -> scoped -> agreed -> training -> accepted | failed -> handed_over ; or declined
    status: Mapped[str] = mapped_column(String(16), default="requested")
    agreed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)


class DataSource(IdMixin, TimestampMixin, Base):
    __tablename__ = "ftlabs_sources"
    engagement_id: Mapped[str] = mapped_column(String(64), index=True)
    descriptor: Mapped[dict] = mapped_column(JSONType, default=dict)
    licence: Mapped[str] = mapped_column(String(80))
    consent: Mapped[dict] = mapped_column(JSONType, default=dict)  # {by, basis, at, scope}
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ip_title_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    added_by: Mapped[str] = mapped_column(String(64))


class Card(IdMixin, TimestampMixin, Base):
    __tablename__ = "ftlabs_cards"
    engagement_id: Mapped[str] = mapped_column(String(64), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # dataset | model
    version: Mapped[int] = mapped_column(Integer, default=1)
    content: Mapped[dict] = mapped_column(JSONType, default=dict)
    author_id: Mapped[str] = mapped_column(String(64))


class EvalLink(IdMixin, TimestampMixin, Base):
    __tablename__ = "ftlabs_evals"
    engagement_id: Mapped[str] = mapped_column(String(64), index=True)
    run_id: Mapped[str] = mapped_column(String(64))
    score: Mapped[float] = mapped_column(Float)
    passed: Mapped[bool] = mapped_column(default=False)


class TrainingJob(IdMixin, TimestampMixin, Base):
    __tablename__ = "ftlabs_jobs"
    engagement_id: Mapped[str] = mapped_column(String(64), index=True)
    spec: Mapped[dict] = mapped_column(JSONType, default=dict)
    estimate: Mapped[dict] = mapped_column(JSONType, default=dict)
    backend_ref: Mapped[str] = mapped_column(String(120), default="")
    result: Mapped[dict] = mapped_column(JSONType, default=dict)  # metrics, artifact URIs, weights sha256
    status: Mapped[str] = mapped_column(String(16), default="submitted")
    submitted_by: Mapped[str] = mapped_column(String(64))


class Handover(IdMixin, TimestampMixin, Base):
    __tablename__ = "ftlabs_handovers"
    engagement_id: Mapped[str] = mapped_column(String(64), index=True)
    weights_sha256: Mapped[str] = mapped_column(String(64))
    owners: Mapped[list] = mapped_column(JSONType, default=list)
    ip_title_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    recorded_by: Mapped[str] = mapped_column(String(64))
    note: Mapped[str] = mapped_column(Text, default="")
