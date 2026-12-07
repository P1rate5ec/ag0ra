"""LLM access behind one interface. Modules never import a vendor SDK directly.

`get_llm()` returns the Anthropic-backed client when AGORA_ANTHROPIC_API_KEY is set
(`agora.core.llm_anthropic`), otherwise `FakeLLM`, which tests also use.
Text from other users or other agents is untrusted input: pass it in `messages`, never in `system`.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from .config import get_settings


@dataclass
class LLMResult:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = "fake"


class LLM(Protocol):
    def complete(
        self, system: str, messages: list[dict[str, str]], max_tokens: int = 1024, tier: str = "standard"
    ) -> LLMResult:
        """messages: [{"role": "user"|"assistant", "content": str}]. tier: "fast" | "standard" | "deep"."""
        ...


@dataclass
class FakeLLM:
    """Scripted LLM. `responses` are returned in order; then `responder` (or a canned echo) is used."""

    responses: list[str] = field(default_factory=list)
    responder: Callable[[str, list[dict[str, str]]], str] | None = None
    calls: list[dict] = field(default_factory=list)

    def complete(self, system, messages, max_tokens=1024, tier="standard"):
        self.calls.append({"system": system, "messages": messages, "max_tokens": max_tokens, "tier": tier})
        if self.responses:
            text = self.responses.pop(0)
        elif self.responder:
            text = self.responder(system, messages)
        else:
            last = messages[-1]["content"] if messages else ""
            text = f"[fake-llm] {last[:200]}"
        return LLMResult(text=text, input_tokens=sum(len(m["content"]) // 4 for m in messages), output_tokens=len(text) // 4)


_llm: LLM | None = None


def get_llm() -> LLM:
    global _llm
    if _llm is None:
        if get_settings().anthropic_api_key:
            from .llm_anthropic import AnthropicLLM

            _llm = AnthropicLLM()
        else:
            _llm = FakeLLM()
    return _llm


def set_llm(llm: LLM) -> None:
    global _llm
    _llm = llm
