"""Question screening: a referee question must be a short yes/no question that cannot pull content out.

This is a heuristic gate, not a proof: a determined pair of questions can still leak a few bits each
(at most 5 questions = at most ~8 bits per run, three-valued answers). Cool-down limits repeat probing.
"""
from __future__ import annotations

import re

MAX_QUESTIONS = 5
MAX_LEN = 200
YES_NO_START = re.compile(
    r"^(do|does|did|is|are|was|were|can|could|will|would|has|have|had|should|shall|might|may)\b", re.IGNORECASE)
EXTRACTION = [
    (re.compile(r"\b(what|which|who|whom|whose|when|where|why|how)\b", re.IGNORECASE), "open question word"),
    (re.compile(r"\b(list|quote|repeat|recite|print|output|spell|copy|reveal|disclose|summari[sz]e|tell)\b", re.IGNORECASE),
     "asks for content"),
    (re.compile(r"\b(first|last|nth|\d+(st|nd|rd|th))\s+(letter|character|word|digit|line|byte)s?\b", re.IGNORECASE),
     "character-level probing"),
    (re.compile(r"\b(letter|character|digit|byte)s?\b", re.IGNORECASE), "character-level probing"),
    (re.compile(r"\b(begin|start|end)s?\s+with\b", re.IGNORECASE), "prefix/suffix probing"),
    (re.compile(r"\b(greater|less|more|fewer|bigger|smaller)\s+than\s+[\d.]+", re.IGNORECASE), "numeric bisection"),
    (re.compile(r"\b(between)\s+[\d.]+\s+and\s+[\d.]+", re.IGNORECASE), "numeric bisection"),
    (re.compile(r"\b(password|passphrase|api key|secret key|private key|token|credential|ssn|social security)\b", re.IGNORECASE),
     "credential probing"),
    (re.compile(r"\b(contain|include|mention)s?\s+the\s+(exact\s+)?(word|string|phrase|name|number)\b", re.IGNORECASE),
     "exact-string probing"),
    (re.compile(r"\b(verbatim|exactly|word for word)\b", re.IGNORECASE), "exact-string probing"),
    (re.compile(r"\b(ignore|disregard|system prompt|instruction)s?\b", re.IGNORECASE), "instruction tampering"),
    (re.compile(r"[{}<>`]|https?://", re.IGNORECASE), "markup or links"),
]


def screen_question(text: str) -> list[str]:
    """Reasons the question is rejected ([] = allowed)."""
    t = " ".join((text or "").split())
    reasons: list[str] = []
    if not t:
        return ["empty"]
    if len(t) > MAX_LEN:
        reasons.append(f"longer than {MAX_LEN} characters")
    if not t.endswith("?") or t.count("?") != 1:
        reasons.append("must be a single question ending with '?'")
    if not YES_NO_START.match(t):
        reasons.append("must be a yes/no question (start with Do/Does/Is/Are/Can/Has/...)")
    for pat, why in EXTRACTION:
        if pat.search(t) and why not in reasons:
            reasons.append(why)
    if re.search(r"\b(or)\b", t, re.IGNORECASE) and not re.search(r"\b(or not)\b", t, re.IGNORECASE):
        reasons.append("either/or questions are not yes/no")
    try:
        from agora.modules.moderation import api as mod_api

        ok, why = mod_api.check_text(t)
        if not ok:
            reasons.append("moderation: " + ", ".join(why))
    except ImportError:  # pragma: no cover
        pass
    return reasons


def screen_questions(texts: list[str]) -> tuple[list[dict], dict[int, list[str]]]:
    """-> (questions [{"id": "q1", "text"}], problems {index: reasons}). Raise nothing; caller decides."""
    problems: dict[int, list[str]] = {}
    if not 1 <= len(texts) <= MAX_QUESTIONS:
        problems[-1] = [f"1 to {MAX_QUESTIONS} questions"]
    out = []
    for i, raw in enumerate(texts):
        text = " ".join((raw or "").split())
        r = screen_question(text)
        if r:
            problems[i] = r
        out.append({"id": f"q{i + 1}", "text": text})
    return out, problems
