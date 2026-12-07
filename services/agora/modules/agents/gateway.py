"""The one production path to the model (`agora.core.llm.get_llm()` is called only here).

Every call is checked, in order, against: the operator kill switch "agents" (tripwire), the provider policy
(confidential material only to a provider the operator confirmed as zero-retention), the rate limit, and the
budget of each scope it is charged to (owner, group, or the system budget for calls no person or group pays for).
After the call one `Usage` row and one audit row are written: metadata only (purpose, tier, model, token counts),
never prompt or answer text. Callers keep untrusted text out of `system` (see `runtime.build_messages`).
"""
from __future__ import annotations

import logging
import os
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agora.core.llm import FakeLLM, get_llm

from .models import Agent, Usage

log = logging.getLogger("agora.agents.gateway")

SYSTEM_SCOPE = ("system", "system")
SYSTEM_RATE_PER_MINUTE = 120  # per purpose, for calls without an agent or owner
SYSTEM_RATE_PER_HOUR = 2000
ZERO_RETENTION_ENV = "AGORA_LLM_ZERO_RETENTION"


class Paused(HTTPException):
    def __init__(self) -> None:
        super().__init__(status_code=503, detail="paused by operator")


class ProviderRefused(HTTPException):
    def __init__(self, why: str) -> None:
        super().__init__(status_code=503, detail=f"AI provider policy: {why}")


def agents_paused(db: Session | None) -> bool:
    """True when the operator turned on the "agents" kill switch. A missing tripwire module means "off"."""
    if db is None:
        return False
    try:
        from agora.modules.tripwire import api as tw
    except ImportError:
        return False
    switch_on = getattr(tw, "switch_on", None)
    return bool(switch_on(db, "agents")) if switch_on is not None else False


def require_not_paused(db: Session | None) -> None:
    if agents_paused(db):
        raise Paused()


def hosted_provider() -> bool:
    """True when the configured model is a real (hosted) provider rather than the in-memory fake."""
    return not isinstance(get_llm(), FakeLLM)


def check_provider_policy(confidential: bool) -> None:
    """Confidential member material (sealed secrets, unpublished questions) goes only to a hosted provider the
    operator has confirmed, by setting AGORA_LLM_ZERO_RETENTION=1, keeps no data and does not train on it."""
    if confidential and hosted_provider() and os.environ.get(ZERO_RETENTION_ENV) != "1":
        raise ProviderRefused("confidential material needs a provider confirmed as zero-retention")


def check_system_rate(db: Session, purpose: str) -> None:
    from .runtime import RateLimited, _now

    now = _now()
    cond = (Usage.owner_id.is_(None), Usage.group_id.is_(None), Usage.agent_id.is_(None), Usage.purpose == purpose)
    for window, cap in ((timedelta(minutes=1), SYSTEM_RATE_PER_MINUTE), (timedelta(hours=1), SYSTEM_RATE_PER_HOUR)):
        n = db.execute(select(func.count(Usage.id)).where(*cond, Usage.created_at >= now - window)).scalar_one()
        if n >= cap:
            raise RateLimited()


def complete(db: Session | None, *, purpose: str, system: str, messages: list[dict[str, str]], tier: str = "standard",
             owner_id: str | None = None, group_id: str | None = None, agent: Agent | None = None,
             actor_id: str | None = None, max_tokens: int = 1024, confidential: bool = False) -> str:
    """Budget-checked, rate-limited, audited model call. Raises 503 when paused or refused by provider policy,
    429 when over budget or rate limit.

    `db=None` is only for the few callers that are handed no session (sealed referee runner, Field Verdict
    runner): those calls still honour the provider policy and are logged (metadata only), but cannot be
    budget-charged or see the kill switch. Pass a session wherever you have one.
    """
    from . import runtime as rt

    tier = tier if tier in rt.TIERS else "standard"
    require_not_paused(db)
    check_provider_policy(confidential)
    if db is None:
        result = get_llm().complete(system, messages, max_tokens=max_tokens, tier=tier)
        log.info("llm.call unbound purpose=%s tier=%s model=%s tokens=%d", purpose, tier, result.model,
                 result.input_tokens + result.output_tokens)
        return result.text.strip()
    is_system = not owner_id and not group_id
    scopes = ([("owner", owner_id)] if owner_id else []) + ([("group", group_id)] if group_id else [])
    if is_system:
        scopes = [SYSTEM_SCOPE]
    est_in = sum(len(m["content"]) for m in messages) // 4 + len(system) // 4
    if is_system and agent is None:
        check_system_rate(db, purpose)
    else:
        rt.check_rate(db, agent.id if agent else None, owner_id)
    rt.check_budget(db, scopes, est_in + max_tokens, rt.estimate_cost(tier, est_in, max_tokens))
    result = get_llm().complete(system, messages, max_tokens=max_tokens, tier=tier)
    cost = rt.estimate_cost(result.model if result.model in rt.PRICES else tier, result.input_tokens, result.output_tokens)
    db.add(Usage(owner_id=owner_id, group_id=group_id, agent_id=agent.id if agent else None, purpose=purpose[:64],
                 model=result.model, input_tokens=result.input_tokens, output_tokens=result.output_tokens, cost_usd=cost))
    rt.audit(db, agent, "llm.call", actor_id=actor_id, group_id=group_id, owner_id=owner_id,
             detail={"purpose": purpose, "tier": tier, "model": result.model, "system_budget": is_system,
                     "tokens": result.input_tokens + result.output_tokens})
    return result.text.strip()
