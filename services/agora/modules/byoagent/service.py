"""Agents, tokens, authentication, audit and limits for bring-your-own agents."""
from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.auth import Principal, age_passed
from agora.core.errors import BadRequest, NotFound
from agora.core.ids import utcnow
from agora.core.models import User

from .models import ByoAgent, ByoAudit, ByoToken
from .plans import DEFAULT_PLAN, PLANS, limits_for

SCOPES = ("people.search", "groups.read", "groups.post", "profile.read", "connect.draft", "terms.read", "a2a.handshake",
          "notifications.read", "connections.read", "approvals.read", "drafts.write")
# What an AI app asks for by default when a member connects it with "Connect your AI". Posting as an AI-labelled
# member of a group (groups.post) and agent-to-agent pre-screening stay opt-in on the consent screen.
# Audit N17: who the member is connected with (connections.read) is opt-in too.
DEFAULT_SCOPES = ("people.search", "groups.read", "profile.read", "connect.draft", "terms.read", "notifications.read",
                  "approvals.read", "drafts.write")
SCOPE_TEXT = {
    "people.search": "Search public profiles to find people for you",
    "groups.read": "Read your groups that allow AI to read",
    "groups.post": "Post AI-labelled messages in groups that allow AI to post",
    "profile.read": "Read the profile fields you chose to share with AI",
    "connect.draft": "Draft connect requests for you to approve (it can never send them)",
    "terms.read": "Read the standing terms people and groups publish for agents",
    "a2a.handshake": "Pre-screen possible matches with other members' agents",
    "notifications.read": "Read your notifications",
    "connections.read": "See who you are connected with (pen names only)",
    "approvals.read": "See what is waiting for your approval",
    "drafts.write": "Draft group posts for you to approve before they go out",
}
TOKEN_PREFIX = "agt_"
MAX_TOKEN_DAYS = 365
# The free (individual) plan's limits, the same dict object as plans.PLANS["individual"]. Live limits per owner come
# from plans.limits_for(db, owner_id), which picks the owner's plan.
LIMITS = PLANS[DEFAULT_PLAN]
DRAFT_TOOLS = ("draft_connect_request", "draft_group_post")


@dataclass
class AgentPrincipal(Principal):
    """Principal of an external agent, with the scopes of the token it used."""

    scopes: frozenset[str] = field(default_factory=frozenset)
    agent_id: str = ""
    owner_id: str = ""
    token_id: str = ""


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _aware(dt: datetime | None) -> datetime | None:
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=utcnow().tzinfo)
    return dt


def create_agent(db: Session, owner_id: str, name: str, description: str = "") -> ByoAgent:
    name = name.strip()
    if not name:
        raise BadRequest("name required")
    active = db.execute(select(func.count(ByoAgent.id)).where(ByoAgent.owner_id == owner_id, ByoAgent.status == "active")).scalar_one()
    if active >= limits_for(db, owner_id)["max_agents"]:
        raise BadRequest("you have reached the number of connected AI agents for your plan; revoke one first")
    user = User(display_name=f"{name} (AI)", is_agent=True, owner_user_id=owner_id, status="active")
    db.add(user)
    db.flush()
    agent = ByoAgent(user_id=user.id, owner_id=owner_id, name=name, description=description[:1000])
    db.add(agent)
    db.flush()
    audit(db, agent.id, owner_id, "agent.created")
    return agent


def get_owned(db: Session, owner_id: str, agent_id: str) -> ByoAgent:
    a = db.get(ByoAgent, agent_id)
    if a is None or a.owner_id != owner_id:
        raise NotFound("agent not found")
    return a


def issue_token(db: Session, agent: ByoAgent, scopes: list[str], expires_in_days: int = 90, label: str = "") -> tuple[ByoToken, str]:
    bad = [s for s in scopes if s not in SCOPES]
    if bad or not scopes:
        raise BadRequest(f"scopes must be a non-empty subset of {', '.join(SCOPES)}")
    if agent.status != "active":
        raise BadRequest("agent is revoked")
    if not 1 <= expires_in_days <= MAX_TOKEN_DAYS:
        raise BadRequest(f"expires_in_days must be 1 to {MAX_TOKEN_DAYS}")
    secret = TOKEN_PREFIX + secrets.token_urlsafe(32)
    tok = ByoToken(agent_id=agent.id, owner_id=agent.owner_id, token_hash=_hash(secret), prefix=secret[:8], label=label[:100],
                   scopes=sorted(set(scopes)), expires_at=utcnow() + timedelta(days=expires_in_days))
    db.add(tok)
    db.flush()
    audit(db, agent.id, agent.owner_id, "token.created", detail={"token_id": tok.id, "scopes": tok.scopes})
    return tok, secret


def revoke_token(db: Session, owner_id: str, token_id: str) -> ByoToken:
    tok = db.get(ByoToken, token_id)
    if tok is None or tok.owner_id != owner_id:
        raise NotFound("token not found")
    if tok.revoked_at is None:
        tok.revoked_at = utcnow()
        audit(db, tok.agent_id, owner_id, "token.revoked", detail={"token_id": tok.id})
    db.flush()
    return tok


def revoke_agent(db: Session, owner_id: str, agent_id: str) -> ByoAgent:
    a = get_owned(db, owner_id, agent_id)
    _revoke(db, a)
    return a


def _revoke(db: Session, a: ByoAgent) -> None:
    now = utcnow()
    if a.status != "revoked":
        a.status, a.revoked_at = "revoked", now
        u = db.get(User, a.user_id)
        if u is not None:
            u.status = "deleted"  # an agent identity can no longer authenticate anywhere
        audit(db, a.id, a.owner_id, "agent.revoked")
        events.publish(db, "byoagent.revoked", {"agent_id": a.id, "owner_id": a.owner_id})
    for t in db.execute(select(ByoToken).where(ByoToken.agent_id == a.id, ByoToken.revoked_at.is_(None))).scalars():
        t.revoked_at = now
    db.flush()


def revoke_all_for_owner(db: Session, owner_id: str) -> int:
    agents = list(db.execute(select(ByoAgent).where(ByoAgent.owner_id == owner_id)).scalars())
    for a in agents:
        _revoke(db, a)
    return len(agents)


def authenticate(db: Session, token: str) -> AgentPrincipal | None:
    if not token or not token.startswith(TOKEN_PREFIX) or len(token) > 200:
        return None
    row = db.execute(select(ByoToken).where(ByoToken.token_hash == _hash(token))).scalar_one_or_none()
    if row is None or not hmac.compare_digest(row.token_hash, _hash(token)):
        return None
    now = utcnow()
    exp = _aware(row.expires_at)
    if row.revoked_at is not None or (exp is not None and exp <= now):
        return None
    agent = db.get(ByoAgent, row.agent_id)
    if agent is None or agent.status != "active":
        return None
    owner, user = db.get(User, agent.owner_id), db.get(User, agent.user_id)
    # Audit N17: only an ACTIVE owner's agents work (deactivated, pending deletion, banned or deleted -> refused).
    if owner is None or owner.status != "active" or user is None or user.status != "active":
        return None
    if not age_passed(owner):  # third-pass N5: an owner without a passed age check gets no agent access either
        return None
    scopes = frozenset(row.scopes or [])
    if row.oauth_grant_id:  # issued through "Connect your AI": only valid under the member's CURRENT consent
        from .models import OAuthGrant

        grant = db.get(OAuthGrant, row.oauth_grant_id)
        if (grant is None or grant.revoked_at is not None or grant.version != row.oauth_grant_version
                or grant.agent_id != agent.id or grant.owner_id != agent.owner_id):
            return None
        scopes &= frozenset(grant.scopes or [])
        if not scopes:
            return None
    row.last_used_at = now
    db.flush()
    return AgentPrincipal(user_id=user.id, roles=set(), is_agent=True, scopes=scopes,
                          agent_id=agent.id, owner_id=agent.owner_id, token_id=row.id)


def audit(db: Session, agent_id: str | None, owner_id: str | None, action: str, outcome: str = "ok", detail: dict | None = None) -> None:
    db.add(ByoAudit(agent_id=agent_id, owner_id=owner_id, action=action, outcome=outcome, detail=detail or {}))
    db.flush()


def _count(db: Session, since: datetime, **where: str) -> int:
    stmt = select(func.count(ByoAudit.id)).where(ByoAudit.created_at >= since)
    for k, v in where.items():
        stmt = stmt.where(getattr(ByoAudit, k) == v)
    return db.execute(stmt).scalar_one()


def check_limits(db: Session, p: AgentPrincipal, action: str) -> str | None:
    """None when allowed, else the reason. Counts calls (any outcome) so denied spam also trips the limit."""
    now = utcnow()
    lim = limits_for(db, p.owner_id)
    if _count(db, now - timedelta(minutes=1), agent_id=p.agent_id, action="call") >= lim["agent_per_minute"]:
        return "rate limit: too many calls per minute for this agent"
    if _count(db, now - timedelta(days=1), owner_id=p.owner_id, action="call") >= lim["owner_per_day"]:
        return "budget: daily call budget for this owner's agents is used up"
    if action == "post_group_message" and _count(db, now - timedelta(hours=1), agent_id=p.agent_id, action="tool.post_group_message") >= lim["posts_per_hour"]:
        return "rate limit: too many posts per hour"
    if action in DRAFT_TOOLS and _count(db, now - timedelta(days=1), agent_id=p.agent_id, action=f"tool.{action}") >= lim["drafts_per_day"]:
        return "rate limit: too many drafts per day"
    return None
