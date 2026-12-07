from types import SimpleNamespace

import anthropic
import httpx
import pytest

from agora.core.llm_anthropic import AnthropicLLM, LLMError, model_for_tier


class _Msgs:
    def __init__(self, resp=None, exc=None):
        self.resp, self.exc, self.calls = resp, exc, []

    def create(self, **kw):
        self.calls.append(kw)
        if self.exc:
            raise self.exc
        return self.resp


def _resp(text="hi", stop="end_turn"):
    return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)], stop_reason=stop, model="m-x",
                           usage=SimpleNamespace(input_tokens=10, output_tokens=5, cache_read_input_tokens=2,
                                                 cache_creation_input_tokens=0))


def _client(resp=None, exc=None):
    msgs, beta = _Msgs(resp, exc), _Msgs(resp, exc)
    return SimpleNamespace(messages=msgs, beta=SimpleNamespace(messages=beta)), msgs, beta


def test_tiers_and_env_override(monkeypatch):
    assert model_for_tier("fast") == "claude-haiku-5-5"
    assert model_for_tier("deep") == "claude-opus-5-5"
    assert model_for_tier("weird") == "claude-sonnet-5-5"
    monkeypatch.setenv("AGORA_LLM_MODEL_STANDARD", "custom-model")
    assert model_for_tier("standard") == "custom-model"


def test_complete_standard_uses_fallbacks_and_counts_tokens():
    client, msgs, beta = _client(_resp("hello"))
    r = AnthropicLLM(client=client).complete("sys", [{"role": "user", "content": "q"}], tier="standard")
    assert r.text == "hello" and r.input_tokens == 12 and r.output_tokens == 5 and r.model == "m-x"
    kw = beta.calls[0]
    assert kw["fallbacks"] == "default" and kw["system"] == "sys" and kw["model"] == "claude-sonnet-5-5"
    assert not msgs.calls


def test_fast_tier_plain_endpoint_low_effort():
    client, msgs, beta = _client(_resp())
    AnthropicLLM(client=client).complete("s", [{"role": "user", "content": "q"}], tier="fast")
    assert msgs.calls[0]["model"] == "claude-haiku-5-5" and msgs.calls[0]["output_config"] == {"effort": "low"}
    assert not beta.calls


def test_refusal_raises():
    client, *_ = _client(_resp("", stop="refusal"))
    with pytest.raises(LLMError) as e:
        AnthropicLLM(client=client).complete("s", [{"role": "user", "content": "q"}])
    assert e.value.kind == "refusal"


def test_rate_limit_maps_to_retryable_error():
    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    exc = anthropic.RateLimitError("slow down", response=httpx.Response(429, request=req), body=None)
    client, *_ = _client(exc=exc)
    with pytest.raises(LLMError) as e:
        AnthropicLLM(client=client, use_fallbacks=False).complete("s", [{"role": "user", "content": "secret"}])
    assert e.value.retryable and "secret" not in str(e.value)
