"""LLM access for paper rooms: the budget-checked gateway (agents.api.ask_llm), charged to the requesting user."""
from __future__ import annotations

from typing import Any


def ask(db: Any, user_id: str | None, purpose: str, system: str, messages: list[dict[str, str]],
        tier: str = "fast", max_tokens: int = 700) -> str:
    """Raises HTTPException 429 when over budget or rate limit, 503 when the operator paused agents. A call without
    a user is charged to the system budget. There is no direct model path: the gateway is the only one."""
    from agora.modules.agents import api as agents_api

    return agents_api.ask_llm(db, user_id, purpose, system, messages, tier=tier, max_tokens=max_tokens)
