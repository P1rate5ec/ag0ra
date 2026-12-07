"""Small text helpers shared by the search sources: matching, scoring and plain-text snippets."""
from __future__ import annotations

import re
from typing import Any

SNIPPET_LEN = 160
_WS = re.compile(r"\s+")
_MD = re.compile(r"[*_`#>~]+")


def plain(value: Any) -> str:
    """Flatten a str or list of str into one line of plain text (light markdown removed)."""
    if isinstance(value, (list, tuple)):
        value = ", ".join(str(v) for v in value if v)
    return _WS.sub(" ", _MD.sub("", str(value or ""))).strip()


def contains(haystack: Any, q: str) -> bool:
    return bool(q) and q.lower() in plain(haystack).lower()


def title_score(title: str, q: str) -> float:
    """1.0 exact, 0.9 prefix, 0.8 word prefix, 0.7 substring, 0 otherwise (case-insensitive)."""
    t, ql = plain(title).lower(), q.lower()
    if not ql or not t:
        return 0.0
    if t == ql:
        return 1.0
    if t.startswith(ql):
        return 0.9
    if any(w.startswith(ql) for w in t.split()):
        return 0.8
    return 0.7 if ql in t else 0.0


def snippet(text: Any, q: str, length: int = SNIPPET_LEN) -> str:
    """A plain-text window of `text` around the first match of `q` (or its start). Clients escape it."""
    s = plain(text)
    if len(s) <= length:
        return s
    i = s.lower().find(q.lower()) if q else -1
    start = max(0, i - length // 3) if i >= 0 else 0
    out = s[start:start + length].strip()
    return ("…" if start > 0 else "") + out + ("…" if start + length < len(s) else "")


def like_pattern(q: str) -> str:
    """`%q%` for SQL LIKE with the wildcard characters escaped (use escape="\\")."""
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def result(type_: str, id_: str, title: str, snippet_: str, url: str, score: float, **extra: Any) -> dict[str, Any]:
    return {"type": type_, "id": id_, "title": plain(title)[:200], "snippet": snippet_, "url": url,
            "score": round(float(score), 4), **extra}
