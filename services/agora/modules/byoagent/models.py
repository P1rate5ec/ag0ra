"""Tables for bring-your-own agents. The agent itself is also a `users` row (is_agent=True)."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin
from agora.core.ids import utcnow


class ByoAgent(Base, IdMixin, TimestampMixin):
    __tablename__ = "byoagent_agents"

    user_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)  # the agent's own User row
    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(String(1000), default="")
    status: Mapped[str] = mapped_column(String(16), default="active")  # active | revoked
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ByoToken(Base, IdMixin):
    """Access token. Only the sha256 of the secret is stored; the secret is shown once."""

    __tablename__ = "byoagent_tokens"

    agent_id: Mapped[str] = mapped_column(String(64), index=True)
    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    prefix: Mapped[str] = mapped_column(String(16))
    label: Mapped[str] = mapped_column(String(100), default="")
    scopes: Mapped[list] = mapped_column(JSONType, default=list)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # Set for tokens issued through "Connect your AI": the grant and its version at issue time. A token is only
    # valid while that grant exists, is not revoked and still has this version (see service.authenticate).
    oauth_grant_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    oauth_grant_version: Mapped[int | None] = mapped_column(Integer, nullable=True)


class ByoAudit(Base, IdMixin):
    """Every call an external agent makes. Metadata only: never message text."""

    __tablename__ = "byoagent_audit"

    agent_id: Mapped[str | None] = mapped_column(String(64), index=True)
    owner_id: Mapped[str | None] = mapped_column(String(64), index=True)
    action: Mapped[str] = mapped_column(String(64), index=True)
    outcome: Mapped[str] = mapped_column(String(24), default="ok")  # ok | denied | limited | error
    detail: Mapped[dict] = mapped_column(JSONType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class A2ATask(Base, IdMixin, TimestampMixin):
    """Pre-screening handshake between two agents (structured, bounded turns)."""

    __tablename__ = "byoagent_a2a_tasks"

    initiator_agent_id: Mapped[str] = mapped_column(String(64), index=True)
    target_agent_id: Mapped[str] = mapped_column(String(64), index=True)
    turns: Mapped[list] = mapped_column(JSONType, default=list)  # [{"agent_id","data"}]
    state: Mapped[str] = mapped_column(String(16), default="working")  # working | completed | canceled
    max_turns: Mapped[int] = mapped_column(Integer, default=4)
    note: Mapped[str] = mapped_column(Text, default="")


# ---------------------------------------------------------------- "Connect your AI" (OAuth 2.1 for MCP clients)

class OAuthClient(Base, IdMixin, TimestampMixin):
    """An AI app (Claude, ChatGPT, an IDE...) known to Agora's sign-in. Registered by DCR or described by a CIMD URL."""

    __tablename__ = "byoagent_oauth_clients"

    client_id: Mapped[str] = mapped_column(String(500), unique=True, index=True)  # cli_... (DCR) or the https CIMD URL
    kind: Mapped[str] = mapped_column(String(8), default="dcr")  # dcr | cimd
    client_name: Mapped[str] = mapped_column(String(200), default="")
    client_uri: Mapped[str] = mapped_column(String(500), default="")
    redirect_uris: Mapped[list] = mapped_column(JSONType, default=list)
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # CIMD cache time


class OAuthRequest(Base, IdMixin, TimestampMixin):
    """One sign-in attempt: created at /authorize, decided by the member on the consent screen, then a one-time code."""

    __tablename__ = "byoagent_oauth_requests"

    client_id: Mapped[str] = mapped_column(String(500), index=True)
    redirect_uri: Mapped[str] = mapped_column(String(1000))
    scopes: Mapped[list] = mapped_column(JSONType, default=list)  # requested (after filtering to known scopes)
    granted: Mapped[list] = mapped_column(JSONType, default=list)  # what the member allowed
    state: Mapped[str] = mapped_column(String(500), default="")
    code_challenge: Mapped[str] = mapped_column(String(128))
    resource: Mapped[str] = mapped_column(String(500), default="")
    status: Mapped[str] = mapped_column(String(12), default="pending")  # pending | approved | denied | used
    owner_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    agent_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    code_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    family_id: Mapped[str | None] = mapped_column(String(64), nullable=True)  # tokens issued from the code (reuse kills them)


class OAuthGrant(Base, IdMixin, TimestampMixin):
    """A member's standing permission for one AI app. One agent identity per (member, app)."""

    __tablename__ = "byoagent_oauth_grants"

    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    client_id: Mapped[str] = mapped_column(String(500), index=True)
    agent_id: Mapped[str] = mapped_column(String(64), index=True)
    scopes: Mapped[list] = mapped_column(JSONType, default=list)
    # Bumped whenever scopes or the agent identity change or the grant is revoked; tokens carry the version they were
    # issued under and stop working when it no longer matches.
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class OAuthRefresh(Base, IdMixin):
    """Refresh token (sha256 only). Rotated on every use; reusing an old one revokes the whole family."""

    __tablename__ = "byoagent_oauth_refresh"

    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    family_id: Mapped[str] = mapped_column(String(64), index=True)
    client_id: Mapped[str] = mapped_column(String(500), index=True)
    agent_id: Mapped[str] = mapped_column(String(64), index=True)
    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    scopes: Mapped[list] = mapped_column(JSONType, default=list)
    access_token_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    grant_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    grant_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AgentGroupGrant(Base, IdMixin, TimestampMixin):
    """An owner's explicit permission for ONE external agent to touch ONE group. An agent never inherits its owner's
    group reach: every group tool needs an active grant here (plus owner membership and the group's ai_policy)."""

    __tablename__ = "byoagent_agent_group_grants"

    agent_id: Mapped[str] = mapped_column(String(64), index=True)  # byoagent_agents.id
    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    group_id: Mapped[str] = mapped_column(String(64), index=True)
    scopes: Mapped[list] = mapped_column(JSONType, default=list)  # subset of grants.GRANT_SCOPES: read | post | draft
    granted_by: Mapped[str] = mapped_column(String(64))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
