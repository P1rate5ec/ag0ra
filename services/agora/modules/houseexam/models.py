"""House Exam tables. Item content is never stored in plaintext here: see store.py."""
from __future__ import annotations

from sqlalchemy import Float, ForeignKey, Integer, LargeBinary, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class Exam(IdMixin, TimestampMixin, Base):
    __tablename__ = "houseexam_exams"
    group_id: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(200))
    created_by: Mapped[str] = mapped_column(String(64))
    canary: Mapped[str] = mapped_column(String(80))
    key_ref: Mapped[str] = mapped_column(String(120))
    store_kind: Mapped[str] = mapped_column(String(32), default="local")
    version: Mapped[int] = mapped_column(Integer, default=1)
    # providers the group approved to see items, e.g. ["fake", "builtin:standard", "endpoint:<id>"]
    approved_providers: Mapped[list] = mapped_column(JSONType, default=list)
    current_model: Mapped[str] = mapped_column(String(200), default="")


class ExamItem(IdMixin, TimestampMixin, Base):
    __tablename__ = "houseexam_items"
    exam_id: Mapped[str] = mapped_column(ForeignKey("houseexam_exams.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # exact | numeric | rubric
    status: Mapped[str] = mapped_column(String(16), default="draft")  # draft | approved | rejected | retired
    version: Mapped[int] = mapped_column(Integer, default=1)
    supersedes: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_kind: Mapped[str] = mapped_column(String(32), default="manual")
    created_by: Mapped[str] = mapped_column(String(64))
    drafted_by_ai: Mapped[bool] = mapped_column(default=False)
    approved_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    store_ref: Mapped[str] = mapped_column(String(200))


class ExamBlob(IdMixin, Base):
    """Local ExamStore backing table: AES-GCM ciphertext under the group's key."""
    __tablename__ = "houseexam_blobs"
    group_id: Mapped[str] = mapped_column(String(64), index=True)
    nonce: Mapped[bytes] = mapped_column(LargeBinary)
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    key_ref: Mapped[str] = mapped_column(String(120))


class Endpoint(IdMixin, TimestampMixin, Base):
    """A model endpoint the group configured on its own server (OpenAI-compatible or Anthropic)."""
    __tablename__ = "houseexam_endpoints"
    group_id: Mapped[str] = mapped_column(String(64), index=True)
    label: Mapped[str] = mapped_column(String(120))
    api_style: Mapped[str] = mapped_column(String(16))  # openai | anthropic
    base_url: Mapped[str] = mapped_column(String(300))
    model: Mapped[str] = mapped_column(String(120))
    secret_env: Mapped[str] = mapped_column(String(120), default="")  # name of env var on the runner, never the key
    created_by: Mapped[str] = mapped_column(String(64))


class ExamRun(IdMixin, TimestampMixin, Base):
    __tablename__ = "houseexam_runs"
    exam_id: Mapped[str] = mapped_column(ForeignKey("houseexam_exams.id"), index=True)
    exam_version: Mapped[int] = mapped_column(Integer)
    model_label: Mapped[str] = mapped_column(String(200))
    provider: Mapped[str] = mapped_column(String(200))
    consent_by: Mapped[str] = mapped_column(String(64))
    consent: Mapped[dict] = mapped_column(JSONType, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="done")
    score: Mapped[float] = mapped_column(Float, default=0.0)
    ci_low: Mapped[float] = mapped_column(Float, default=0.0)
    ci_high: Mapped[float] = mapped_column(Float, default=0.0)
    results: Mapped[list] = mapped_column(JSONType, default=list)  # [{item_id, score, passed, graded_by}] no content
    canary_leak: Mapped[bool] = mapped_column(default=False)
    note: Mapped[str] = mapped_column(Text, default="")
