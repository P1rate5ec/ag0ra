"""ModelRunner: anything that can answer a question. Item text and model output are untrusted.

- FakeRunner: default and tests.
- BuiltinTierRunner: Agora's built-in LLM tiers via `agents.api.ask_llm` (budget-checked).
- EndpointRunner: an OpenAI-compatible or Anthropic endpoint the group runs on its own server. Takes an
  injectable httpx transport; the API key is read from an env var on the runner host, never stored by Agora.
"""
from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from sqlalchemy.orm import Session

ANSWER_SYSTEM = ("You are sitting a private exam. Answer the question in the user message as precisely as you can. "
                 "Give the final answer on the last line.")


class ModelRunner(Protocol):
    provider: str
    label: str

    def answer(self, question: str) -> str: ...


@dataclass
class FakeRunner:
    answers: dict[str, str] = field(default_factory=dict)
    default: str = ""
    responder: Callable[[str], str] | None = None
    label: str = "fake-model"
    provider: str = "fake"
    seen: list[str] = field(default_factory=list)

    def answer(self, question: str) -> str:
        self.seen.append(question)
        if question in self.answers:
            return self.answers[question]
        return self.responder(question) if self.responder else self.default


@dataclass
class BuiltinTierRunner:
    db: Session
    owner_id: str
    group_id: str | None = None
    tier: str = "standard"

    @property
    def provider(self) -> str:
        return f"builtin:{self.tier}"

    @property
    def label(self) -> str:
        return f"agora-{self.tier}"

    def answer(self, question: str) -> str:
        from agora.modules.agents import api as agents_api

        msg = agents_api.wrap_untrusted("exam question", question)
        return agents_api.ask_llm(self.db, self.owner_id, "houseexam.answer", ANSWER_SYSTEM,
                                  [{"role": "user", "content": msg}], tier=self.tier, group_id=self.group_id)


@dataclass
class EndpointRunner:
    endpoint_id: str
    api_style: str  # openai | anthropic
    base_url: str
    model: str
    secret_env: str = ""
    transport: object | None = None  # httpx.BaseTransport, injected in tests

    @property
    def provider(self) -> str:
        return f"endpoint:{self.endpoint_id}"

    @property
    def label(self) -> str:
        return self.model

    def answer(self, question: str) -> str:
        import httpx

        key = os.environ.get(self.secret_env, "") if self.secret_env else ""
        with httpx.Client(base_url=self.base_url, transport=self.transport, timeout=120) as c:  # type: ignore[arg-type]
            if self.api_style == "anthropic":
                r = c.post("/v1/messages", headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
                           json={"model": self.model, "max_tokens": 1024, "system": ANSWER_SYSTEM,
                                 "messages": [{"role": "user", "content": question}]})
                r.raise_for_status()
                return "".join(b.get("text", "") for b in r.json().get("content", []))
            r = c.post("/v1/chat/completions", headers={"Authorization": f"Bearer {key}"} if key else {},
                       json={"model": self.model, "messages": [{"role": "system", "content": ANSWER_SYSTEM},
                                                               {"role": "user", "content": question}]})
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"]
