"""The agents gateway is the only production path to the model: no module calls `get_llm(` or a vendor SDK."""
from __future__ import annotations

import re
from pathlib import Path

AGORA = Path(__file__).resolve().parents[2] / "agora"
# Exact allow-list (paths relative to services/agora). agora/core/ defines the client and is allowed as a whole.
GATEWAY_FILES = {"modules/agents/gateway.py"}
PATTERNS = [re.compile(p) for p in (r"\bget_llm\s*\(", r"\bllm_anthropic\b", r"\bAnthropicLLM\b",
                                    r"^\s*(import|from)\s+anthropic\b", r"\b_llm\s*\.\s*complete\s*\(")]


def offenders() -> list[str]:
    out = []
    for path in sorted(AGORA.rglob("*.py")):
        rel = path.relative_to(AGORA).as_posix()
        if rel.startswith("core/") or rel in GATEWAY_FILES:
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if any(p.search(line) for p in PATTERNS):
                out.append(f"agora/{rel}:{n}: {line.strip()}")
    return out


def test_no_direct_llm_calls_outside_gateway():
    found = offenders()
    assert not found, "call agents.api.ask_llm (the LLM gateway) instead of the model directly:\n" + "\n".join(found)


def test_allow_list_is_exact():
    for rel in GATEWAY_FILES:
        assert re.search(r"\bget_llm\s*\(", (AGORA / rel).read_text(encoding="utf-8")), f"{rel} no longer needs allowing"
