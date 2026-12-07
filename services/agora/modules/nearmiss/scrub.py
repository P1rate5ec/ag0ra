"""Automatic scrub for emails, keys, URLs and similar identifiers. Conservative: over-redact rather than leak."""
from __future__ import annotations

import re

_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    ("email", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "[email]"),
    ("url", re.compile(r"(?:https?|ftp|ssh)://\S+|\bwww\.\S+", re.IGNORECASE), "[url]"),
    ("key", re.compile(r"\b(?:sk|pk|rk|xox[abprs]|ghp|gho|ghs|github_pat|AKIA|ASIA|AIza|glpat)[-_A-Za-z0-9]{8,}\b"), "[key]"),
    ("key", re.compile(r"(?i)\b(?:bearer|token|api[_-]?key|secret|password|passwd)\s*[:=]?\s*\S{6,}"), "[key]"),
    ("key", re.compile(r"\b[A-Fa-f0-9]{32,}\b"), "[key]"),
    ("key", re.compile(r"\b[A-Za-z0-9+/_-]{40,}={0,2}"), "[key]"),
    ("ip", re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), "[ip]"),
    ("phone", re.compile(r"(?<!\w)\+?\d[\d\s().-]{8,}\d"), "[phone]"),
    ("path", re.compile(r"(?:/Users|/home)/[\w.-]+(?:/[\w.-]+)*"), "[path]"),
]


def scrub(text: str) -> tuple[str, dict[str, int]]:
    counts: dict[str, int] = {}
    for kind, pat, repl in _PATTERNS:
        text, n = pat.subn(repl, text)
        if n:
            counts[kind] = counts.get(kind, 0) + n
    return text, counts
