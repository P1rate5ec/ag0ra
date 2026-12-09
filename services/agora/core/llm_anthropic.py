"""Anthropic (Claude) implementation of the `LLM` protocol in `agora.core.llm`.

Tiers map to models, each overridable by env:
  fast     -> AGORA_LLM_MODEL_FAST      (default claude-haiku-5-5)
  standard -> AGORA_LLM_MODEL_STANDARD  (default claude-sonnet-5-5)
  deep     -> AGORA_LLM_MODEL_DEEP      (default claude-opus-5-5)
The SDK retries transient errors (429/5xx/connection) itself (AGORA_LLM_MAX_RETRIES, default 2) with a per-request
timeout (AGORA_LLM_TIMEOUT_SECONDS, default 60): a slow provider holds a request for minutes at most, not forever;
anything left is raised as `LLMError` with no prompt text in the message (prompts may be private).
"""
from __future__ import annotations

import logging
import os
from typing import Any

from .llm import LLMResult

log = logging.getLogger("agora.llm")

DEFAULT_MODELS = {"fast": "claude-haiku-5-5", "standard": "claude-sonnet-5-5", "deep": "claude-opus-5-5"}
# Models that support the server-side refusal fallback ("fallbacks": "default").
_FALLBACK_MODELS = ("claude-opus-5-5", "claude-sonnet-5-5", "claude-opus-5", "claude-fable-5-1", "claude-fable-5-2")
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class LLMError(RuntimeError):
    """The model call failed after the SDK's retries, or the model refused."""

    def __init__(self, message: str, kind: str = "error", retryable: bool = False):
        super().__init__(message)
        self.kind = kind
        self.retryable = retryable


def model_for_tier(tier: str) -> str:
    tier = tier if tier in DEFAULT_MODELS else "standard"
    return os.environ.get(f"AGORA_LLM_MODEL_{tier.upper()}") or DEFAULT_MODELS[tier]


DEFAULT_TIMEOUT_SECONDS = 60.0
DEFAULT_MAX_RETRIES = 2


def _env_number(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return default


def timeout_seconds() -> float:
    """Per-request timeout for the model call: AGORA_LLM_TIMEOUT_SECONDS (default 60, at least 5)."""
    return max(5.0, _env_number("AGORA_LLM_TIMEOUT_SECONDS", DEFAULT_TIMEOUT_SECONDS))


def retries_setting() -> int:
    """SDK retries of transient errors: AGORA_LLM_MAX_RETRIES (default 2, 0..5)."""
    return min(5, max(0, int(_env_number("AGORA_LLM_MAX_RETRIES", DEFAULT_MAX_RETRIES))))


class AnthropicLLM:
    def __init__(self, client: Any | None = None, api_key: str | None = None, max_retries: int | None = None,
                 timeout: float | None = None, use_fallbacks: bool | None = None):
        max_retries = retries_setting() if max_retries is None else max_retries
        timeout = timeout_seconds() if timeout is None else timeout
        if client is None:
            import anthropic

            from .config import get_settings

            client = anthropic.Anthropic(api_key=api_key or get_settings().anthropic_api_key or None,
                                         max_retries=max_retries, timeout=timeout)
        self.client = client
        if use_fallbacks is None:
            use_fallbacks = os.environ.get("AGORA_LLM_FALLBACKS", "1") not in ("0", "false", "")
        self.use_fallbacks = use_fallbacks

    def complete(self, system: str, messages: list[dict[str, str]], max_tokens: int = 1024, tier: str = "standard") -> LLMResult:
        import anthropic

        model = model_for_tier(tier)
        kwargs: dict[str, Any] = {"model": model, "max_tokens": max_tokens, "system": system,
                                  "messages": [{"role": m["role"], "content": m["content"]} for m in messages]}
        if tier == "fast":
            kwargs["output_config"] = {"effort": "low"}
        try:
            if self.use_fallbacks and model in _FALLBACK_MODELS:
                resp = self.client.beta.messages.create(betas=[FALLBACK_BETA], fallbacks="default", **kwargs)
            else:
                resp = self.client.messages.create(**kwargs)
        except anthropic.BadRequestError as e:
            raise LLMError(f"bad request to model {model} (status {e.status_code})", "bad_request") from e
        except anthropic.AuthenticationError as e:
            raise LLMError("anthropic authentication failed", "auth") from e
        except anthropic.PermissionDeniedError as e:
            raise LLMError("anthropic permission denied", "permission") from e
        except anthropic.NotFoundError as e:
            raise LLMError(f"model not found: {model}", "not_found") from e
        except anthropic.RateLimitError as e:
            raise LLMError("rate limited after retries", "rate_limit", retryable=True) from e
        except anthropic.APIStatusError as e:
            raise LLMError(f"anthropic API error (status {e.status_code})", "api", retryable=e.status_code >= 500) from e
        except anthropic.APIConnectionError as e:
            raise LLMError("could not reach the anthropic API", "connection", retryable=True) from e

        if getattr(resp, "stop_reason", None) == "refusal":
            raise LLMError("the model declined this request", "refusal")
        text = "".join(getattr(b, "text", "") for b in resp.content if getattr(b, "type", None) == "text")
        usage = getattr(resp, "usage", None)
        in_tok = (getattr(usage, "input_tokens", 0) or 0) + (getattr(usage, "cache_read_input_tokens", 0) or 0) \
            + (getattr(usage, "cache_creation_input_tokens", 0) or 0)
        out_tok = getattr(usage, "output_tokens", 0) or 0
        if getattr(resp, "stop_reason", None) == "max_tokens":
            log.info("llm output hit max_tokens (model=%s)", model)
        return LLMResult(text=text, input_tokens=int(in_tok), output_tokens=int(out_tok), model=getattr(resp, "model", model) or model)
