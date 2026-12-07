"""Workspace tables. No secret is ever stored here: only public keys, fingerprints and billing state."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin
from agora.core.ids import utcnow


class Workspace(Base, IdMixin, TimestampMixin):
    __tablename__ = "workspaces_workspaces"

    group_id: Mapped[str] = mapped_column(String(64), index=True)
    created_by: Mapped[str] = mapped_column(String(64))
    provider: Mapped[str] = mapped_column(String(16), default="fake")  # fake | vultr | manual
    region: Mapped[str] = mapped_column(String(32))
    country: Mapped[str] = mapped_column(String(8), default="")
    plan: Mapped[str] = mapped_column(String(64))
    template: Mapped[str] = mapped_column(String(32))
    monthly_price_minor: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    # requested | awaiting_funds | provisioning | active | low_balance | grace | paused | ended | failed
    state: Mapped[str] = mapped_column(String(20), default="requested", index=True)
    instance_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    main_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    hostname: Mapped[str] = mapped_column(String(255), default="")
    snapshot_ids: Mapped[list] = mapped_column(JSONType, default=list)
    upload_rules: Mapped[list] = mapped_column(JSONType, default=list)
    wallet_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Billing: the period currently paid for is [period_start, paid_until).
    billing_period: Mapped[int] = mapped_column(Integer, default=0)  # number of periods paid so far
    paid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    grace_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    low_balance_notified_period: Mapped[int] = mapped_column(Integer, default=-1)
    grace_days: Mapped[int] = mapped_column(Integer, default=14)
    # Fair-share billing: {"mode": "one_payer"|"equal"|"custom", "payer_id"?: str, "shares"?: {user_id: weight}}
    billing_split: Mapped[dict] = mapped_column(JSONType, default=dict)
    # Optional Shamir policy for the recovery secret (split happens client-side): {"k": 3, "n": 5}
    shamir_policy: Mapped[dict] = mapped_column(JSONType, default=dict)
    end_requested_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    end_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    url_posted: Mapped[bool] = mapped_column(default=False)
    # Tool bundles picked at creation (installs.validate()): {"fields", "bundles", "tools", "with_optional", "tiers"}
    installs: Mapped[dict | None] = mapped_column(JSONType, nullable=True)


class WorkspaceKey(Base, IdMixin):
    """An admin's PUBLIC X25519 key (age recipient). Agora never holds the private half."""

    __tablename__ = "workspaces_keys"
    __table_args__ = (UniqueConstraint("workspace_id", "user_id"),)

    workspace_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    age_recipient: Mapped[str] = mapped_column(String(128))
    fingerprint: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class WorkspaceEvent(Base, IdMixin):
    """Audit trail: every state change and admin action, append-only."""

    __tablename__ = "workspaces_events"

    workspace_id: Mapped[str] = mapped_column(String(64), index=True)
    actor_id: Mapped[str | None] = mapped_column(String(64), nullable=True)  # None = system (tick job)
    action: Mapped[str] = mapped_column(String(64))
    from_state: Mapped[str | None] = mapped_column(String(20), nullable=True)
    to_state: Mapped[str | None] = mapped_column(String(20), nullable=True)
    details: Mapped[dict] = mapped_column(JSONType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class WorkspaceCharge(Base, IdMixin):
    """One row per billing period attempt that succeeded: makes billing idempotent per period."""

    __tablename__ = "workspaces_charges"
    __table_args__ = (UniqueConstraint("workspace_id", "period"),)

    workspace_id: Mapped[str] = mapped_column(String(64), index=True)
    period: Mapped[int] = mapped_column(Integer)
    amount_minor: Mapped[int] = mapped_column(Integer)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ExportRequest(Base, IdMixin, TimestampMixin):
    """A member asks for an export of their own data. Agora cannot read the workspace, so this records the
    request and tells admins; the export itself runs on the group's server (or the member downloads it)."""

    __tablename__ = "workspaces_export_requests"

    workspace_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(16), default="requested")  # requested | done
    note: Mapped[str] = mapped_column(String(500), default="")


class OperatorTask(Base, IdMixin, TimestampMixin):
    """Work for a human operator (manual providers such as FlokiNET)."""

    __tablename__ = "workspaces_operator_tasks"

    workspace_id: Mapped[str] = mapped_column(String(64), index=True)
    provider: Mapped[str] = mapped_column(String(16))
    action: Mapped[str] = mapped_column(String(32))
    details: Mapped[dict] = mapped_column(JSONType, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)  # pending | done
    result: Mapped[dict] = mapped_column(JSONType, default=dict)
    completed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)


class OwnServer(Base, IdMixin, TimestampMixin):
    """A machine the group already owns, enrolled as a workspace (provider `own_server`). Public key only.

    `declaration` is the group's OWN statement (who administers the machine, policy reference, whether it is an
    attested environment for controlled data). Agora verifies nothing in it.
    """

    __tablename__ = "workspaces_own_servers"

    workspace_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    machine_public_key: Mapped[str | None] = mapped_column(String(64), nullable=True)  # base64 Ed25519, 32 bytes
    fingerprint: Mapped[str] = mapped_column(String(64), default="")
    declaration: Mapped[dict] = mapped_column(JSONType, default=dict)
    encrypted_volume: Mapped[bool] = mapped_column(default=True)
    platform_fee_enabled: Mapped[bool] = mapped_column(default=False)  # flat fee flag, off by default
    last_seq: Mapped[int] = mapped_column(Integer, default=0)
    enrolled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_report: Mapped[dict] = mapped_column(JSONType, default=dict)
    detached_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class EnrolmentToken(Base, IdMixin):
    """One-time, short-lived enrolment token. Only its SHA-256 is stored."""

    __tablename__ = "workspaces_enrol_tokens"

    workspace_id: Mapped[str] = mapped_column(String(64), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_by: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class MeshDevice(Base, IdMixin):
    """A mesh node or key request. The key secret itself is never stored (shown once to the requester)."""

    __tablename__ = "workspaces_mesh_devices"

    workspace_id: Mapped[str] = mapped_column(String(64), index=True)
    group_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)  # None = the server
    kind: Mapped[str] = mapped_column(String(8))  # device | server
    label: Mapped[str] = mapped_column(String(64), default="")
    node_name: Mapped[str] = mapped_column(String(64), default="")  # hostname the key asks the device to use
    key_id: Mapped[str] = mapped_column(String(64), default="")
    key_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    state: Mapped[str] = mapped_column(String(12), default="pending")  # pending | active | expired | revoked
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class UsageReport(Base, IdMixin):
    """Usage units per member for one billing period (reported by an admin or by the server's signed report)."""

    __tablename__ = "workspaces_usage"
    __table_args__ = (UniqueConstraint("workspace_id", "period", "user_id"),)

    workspace_id: Mapped[str] = mapped_column(String(64), index=True)
    period: Mapped[int] = mapped_column(Integer)
    user_id: Mapped[str] = mapped_column(String(64))
    units: Mapped[int] = mapped_column(Integer)  # e.g. CPU-seconds or GB-hours; integers only
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Sponsorship(Base, IdMixin):
    """A sponsor covers a member's share of the workspace bill, up to a monthly cap, until revoked."""

    __tablename__ = "workspaces_sponsorships"

    workspace_id: Mapped[str] = mapped_column(String(64), index=True)
    sponsor_user_id: Mapped[str] = mapped_column(String(64), index=True)
    beneficiary_user_id: Mapped[str] = mapped_column(String(64))
    max_monthly_minor: Mapped[int] = mapped_column(Integer)
    active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
