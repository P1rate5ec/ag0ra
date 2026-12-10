""""Why this post?": a plain record of how one For you item was ranked.

Privacy: everything here is the viewer's own data or something they can already see (that they follow the author,
that the post is public, fields the author lets them see). It never names a group, never says who else liked a post,
and carries no raw vectors. The web app turns the codes into sentences (i18n keys `fy.*`).
"""
from __future__ import annotations

from typing import Any

from .scoring import Candidate

MAX_REASONS = 3
MIN_SHARE = 0.08  # a signal must carry at least this share of the score to be named
CONTENT_LEADS = ("answers", "asks", "match", "topic", "taste")  # ties: the earlier one leads
LEAD_SHARE = 0.6
SOURCE_ORDER = ("following", "circle", "similar", "recent")


def lead(c: Candidate) -> str:
    """The one-line answer: the relationship if there is one, else how the post was found."""
    if c.mine:
        return "yours"
    if c.follows_author:
        return "following"
    if c.via_repost:
        return "repost"
    if c.connected:
        return "connection"
    if c.group_mate:
        return "group"
    content = {k: c.contributions.get(k, 0.0) for k in CONTENT_LEADS}
    top = max(content.values())
    if top <= 0:
        return "recent"
    # The most specific reason that carries real weight leads (an answer to your question beats "on your topic").
    return next(k for k in CONTENT_LEADS if content[k] >= LEAD_SHARE * top)


def why(c: Candidate) -> dict[str, Any]:
    total = c.base or 1.0
    ranked = sorted(((k, v) for k, v in c.contributions.items() if v > 0 and v / total >= MIN_SHARE),
                    key=lambda kv: kv[1], reverse=True)[:MAX_REASONS]
    reasons: list[dict[str, Any]] = []
    for code, value in ranked:
        r: dict[str, Any] = {"code": code, "share": round(value / total, 2)}
        if code == "field":
            r["fields"] = c.shared_fields[:3]
        if code == "tie":
            r["tie"] = "connection" if c.connected else "group"
        reasons.append(r)
    return {
        "lead": lead(c),
        "source": next((s for s in SOURCE_ORDER if s in c.sources), "recent"),
        "reasons": reasons,
        "adjustments": [{"code": k, "factor": round(v, 2)} for k, v in c.multipliers.items()],
    }
