"""Tables for the AI agents service. Agents themselves are `users` rows (is_agent=True); these tables hold the rest."""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import BigInteger, Boolean, DateTime, Float, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin
from agora.core.ids import utcnow

APPROVAL_POLICY_VERSION = "2026-12-a"  # bump to invalidate every outstanding approval
APPROVAL_TTL = timedelta(days=7)


def _approval_expiry() -> datetime:
    return utcnow() + APPROVAL_TTL


class Agent(Base, IdMixin, TimestampMixin):
    __tablename__ = "agents_agents"

    user_id: Mapped[str] = mapped_column(String(64), index=True)  # the agent's own User row
    owner_user_id: Mapped[str | None] = mapped_column(String(64), index=True)  # None = system agent
    kind: Mapped[str] = mapped_column(String(32))  # group_assistant | personal
    group_id: Mapped[str | None] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(200))
    bot_email: Mapped[str] = mapped_column(String(320), default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)


class AgentSettings(Base, IdMixin, TimestampMixin):
    """Per-human AI settings. AI is off by default for private content."""

    __tablename__ = "agents_settings"

    user_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    ai_opt_in: Mapped[bool] = mapped_column(Boolean, default=False)
    allow_prescreen: Mapped[bool] = mapped_column(Boolean, default=True)
    allow_rooms: Mapped[bool] = mapped_column(Boolean, default=True)
    shareable_fields: Mapped[list] = mapped_column(JSONType, default=list)
    tiers: Mapped[dict] = mapped_column(JSONType, default=dict)  # feature -> fast|standard|deep


class AgentMemory(Base, IdMixin, TimestampMixin):
    __tablename__ = "agents_memory"

    agent_id: Mapped[str] = mapped_column(String(64), index=True)
    scope: Mapped[str] = mapped_column(String(200), index=True)  # e.g. "group:<id>:<topic>" or "owner"
    summary: Mapped[str] = mapped_column(Text, default="")
    recent: Mapped[list] = mapped_column(JSONType, default=list)  # [{"role","content"}]
    agent_chain: Mapped[int] = mapped_column(Integer, default=0)  # consecutive agent-triggered replies


class Budget(Base, IdMixin, TimestampMixin):
    __tablename__ = "agents_budgets"

    scope_type: Mapped[str] = mapped_column(String(16), index=True)  # owner | group
    scope_id: Mapped[str] = mapped_column(String(64), index=True)
    daily_tokens: Mapped[int] = mapped_column(Integer)
    monthly_tokens: Mapped[int] = mapped_column(Integer)
    daily_usd: Mapped[float] = mapped_column(Float)
    monthly_usd: Mapped[float] = mapped_column(Float)


class Usage(Base, IdMixin):
    __tablename__ = "agents_usage"

    owner_id: Mapped[str | None] = mapped_column(String(64), index=True)
    group_id: Mapped[str | None] = mapped_column(String(64), index=True)
    agent_id: Mapped[str | None] = mapped_column(String(64), index=True)
    purpose: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(64))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class BudgetCounter(Base, IdMixin):
    """Running total (settled usage + in-flight reservations) of one budget scope for one period (audit H5).
    The gateway reserves with a conditional UPDATE (`tokens + est <= limit`), so concurrent calls cannot all pass a
    stale check; it settles to the actual usage after the call. period: "d:YYYY-MM-DD" or "m:YYYY-MM" (UTC).
    Seeded from `agents_usage` when first created."""

    __tablename__ = "agents_budget_counters"
    __table_args__ = (UniqueConstraint("scope_type", "scope_id", "period", name="uq_agents_budget_counters_scope"),)

    scope_type: Mapped[str] = mapped_column(String(16))  # owner | group | system
    scope_id: Mapped[str] = mapped_column(String(64))
    period: Mapped[str] = mapped_column(String(16))
    tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    usd: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class AuditLog(Base, IdMixin):
    """Every agent action. Holds metadata only, never message or prompt text."""

    __tablename__ = "agents_audit"

    agent_id: Mapped[str | None] = mapped_column(String(64), index=True)
    owner_id: Mapped[str | None] = mapped_column(String(64), index=True)
    actor_id: Mapped[str | None] = mapped_column(String(64), index=True)  # human who triggered it
    action: Mapped[str] = mapped_column(String(64), index=True)
    group_id: Mapped[str | None] = mapped_column(String(64))
    detail: Mapped[dict] = mapped_column(JSONType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class Approval(Base, IdMixin, TimestampMixin):
    """Anything an agent would do in its owner's name waits here for the human."""

    __tablename__ = "agents_approvals"

    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    agent_id: Mapped[str | None] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(32))  # post | intro_note | connect_request | accept_request
    payload: Mapped[dict] = mapped_column(JSONType, default=dict)
    # pending | approved | rejected. An approved row executes once: consumed_at is set by one conditional UPDATE.
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Binding, fixed when the human approves: the executed action must match all of these (see approvals.py).
    target_id: Mapped[str | None] = mapped_column(String(64), nullable=True)  # group / user / request id
    params_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)  # sha256 of the normalized binding
    policy_version: Mapped[str] = mapped_column(String(32), default=APPROVAL_POLICY_VERSION)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_approval_expiry, index=True)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Prescreen(Base, IdMixin, TimestampMixin):
    __tablename__ = "agents_prescreens"

    user_a: Mapped[str] = mapped_column(String(64), index=True)
    user_b: Mapped[str] = mapped_column(String(64), index=True)
    turns: Mapped[list] = mapped_column(JSONType, default=list)
    report_a: Mapped[dict] = mapped_column(JSONType, default=dict)
    report_b: Mapped[dict] = mapped_column(JSONType, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="done")


class Room(Base, IdMixin, TimestampMixin):
    __tablename__ = "agents_rooms"

    group_id: Mapped[str] = mapped_column(String(64), index=True)
    created_by: Mapped[str] = mapped_column(String(64), index=True)
    question: Mapped[str] = mapped_column(Text, default="")
    agent_ids: Mapped[list] = mapped_column(JSONType, default=list)
    rounds_done: Mapped[int] = mapped_column(Integer, default=0)
    max_rounds: Mapped[int] = mapped_column(Integer, default=3)
    summary: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | done


class GroupAiWindow(Base, IdMixin, TimestampMixin):
    """Since when a group's ai_policy has let AI read it (audit N9). AI context uses only messages posted at or after
    `ai_since`; None = humans-only now. One row per group, updated on `group.ai_policy_changed`."""

    __tablename__ = "agents_group_ai_windows"

    group_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    policy: Mapped[str] = mapped_column(String(16), default="humans_only")
    ai_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
