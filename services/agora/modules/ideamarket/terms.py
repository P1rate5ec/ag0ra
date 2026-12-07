"""Idea Agreement terms and template. NOT reviewed by a lawyer (see docs/NEEDS_HUMAN.md)."""
from __future__ import annotations

import hashlib
import re
from typing import Any

from agora.core.errors import BadRequest

NOTICE = ("Ideas alone are generally not legally protectable. The seal proves what you wrote and when; it is not "
          "a patent or other IP right. The Idea Agreement is a template that has not been reviewed for your "
          "situation, and this is not legal advice. No equity is offered or accepted in Idea Market. "
          "Agora never holds funds.")
DEFAULT_PCT, MAX_PCT, DEFAULT_YEARS, MAX_YEARS = 5.0, 25.0, 5, 20
KNOWN_KEYS = {"revenue_share_pct", "years", "cap_minor", "credit", "note"}
# v1 has NO equity (securities risk). "revenue share" is the only allowed use of the word "share".
_EQUITY = re.compile(r"\b(equity|shares|shareholder\w*|shareholding\w*|stock\w*|warrants?|options?|convertible|"
                     r"ownership stake|securit(?:y|ies))\b|(?<!revenue )(?<!revenue-)\bshare\b", re.IGNORECASE)


def mentions_equity(text: str) -> bool:
    return bool(_EQUITY.search(text.replace("_", " ")))


def normalize(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Validated terms with defaults: credit + 5% of net revenue for 5 years, optional cap. Rejects equity."""
    raw = dict(raw or {})
    for key, value in raw.items():
        if key not in KNOWN_KEYS:
            if mentions_equity(key) or (isinstance(value, str) and mentions_equity(value)):
                raise BadRequest("equity, shares or other securities are not allowed in Idea Market terms (v1)")
            raise BadRequest(f"unknown term: {key[:40]}")
    note = str(raw.get("note") or "")[:500]
    if mentions_equity(note):
        raise BadRequest("equity, shares or other securities are not allowed in Idea Market terms (v1)")
    try:
        pct = float(raw.get("revenue_share_pct", DEFAULT_PCT))
        years = int(raw.get("years", DEFAULT_YEARS))
        cap = raw.get("cap_minor")
        cap = int(cap) if cap is not None else None
    except (TypeError, ValueError) as exc:
        raise BadRequest("terms must be numbers") from exc
    if not 0 <= pct <= MAX_PCT:
        raise BadRequest(f"revenue_share_pct must be between 0 and {MAX_PCT:g}")
    if not 1 <= years <= MAX_YEARS:
        raise BadRequest(f"years must be between 1 and {MAX_YEARS}")
    if cap is not None and cap <= 0:
        raise BadRequest("cap_minor must be positive")
    credit = bool(raw.get("credit", True))
    if pct == 0 and not credit:
        raise BadRequest("terms need a revenue share, a credit, or both")
    return {"revenue_share_pct": pct, "years": years, "cap_minor": cap, "credit": credit, "note": note}


def agreement_text(title: str, idea_sha256: str, seal_id: str, terms: dict[str, Any]) -> str:
    """The exact text both humans sign. It names the idea by title and hash only, never its content."""
    cap = f"capped at {terms['cap_minor']} (minor currency units) in total" if terms.get("cap_minor") else "no cap"
    lines = [
        "AGORA IDEA AGREEMENT (template v1, not lawyer-reviewed)",
        f"Idea: \"{title}\" (SHA-256 {idea_sha256}, seal {seal_id}).",
        "1. The originator reveals the full idea to the builder after both have signed.",
        "2. The builder uses the idea only to build the product or work discussed, and keeps it confidential.",
        (f"3. Revenue share: {terms['revenue_share_pct']:g}% of net revenue from that product or work for "
         f"{terms['years']} years from first revenue, {cap}."),
        f"4. Credit: {'the originator is credited as the source of the idea' if terms.get('credit') else 'none'}.",
        "5. No equity, shares, options or other securities are granted or promised.",
        ("6. Ideas alone are generally not legally protectable; this agreement is a contract between the two "
         "signers, its enforceability depends on their jurisdictions, and Agora is not a party, does not hold "
         "funds and does not give legal advice."),
    ]
    if terms.get("note"):
        lines.append(f"Note from the originator: {terms['note']}")
    return "\n".join(lines)


def agreement_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()
