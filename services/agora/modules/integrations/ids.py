"""Strict identifier validation shared by the routes, the service and the HTTP clients (no imports from the rest of
the module, so the clients can use it too). An id that does not pass here never reaches an external API: OpenAlex
filters treat `|` as OR and `,` as "and another filter", and a `/` would change the request path."""
from __future__ import annotations

import re

_ORCID = re.compile(r"^(?:https?://orcid\.org/)?(\d{4})-?(\d{4})-?(\d{4})-?(\d{3}[\dXx])$")
_ORCID_CANON = re.compile(r"^\d{4}-\d{4}-\d{4}-\d{3}[\dX]$")
_AUTHOR = re.compile(r"^(?:https?://openalex\.org/)?(A\d{3,15})$")
_AUTHOR_CANON = re.compile(r"^A\d{1,15}$")
# Per-source account ids for the other importable sources (path segments or search terms in their APIs).
_OTHER = {
    "semanticscholar": re.compile(r"^\d{1,15}$"),
    "zotero": re.compile(r"^\d{1,15}$"),
    "github": re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$"),
    "arxiv": re.compile(r"^[^\x00-\x1f\"()\[\]:]{2,100}$"),
}


def orcid_checksum_ok(digits15: str, check: str) -> bool:
    """ISO 7064 mod 11-2 (the ORCID check digit)."""
    total = 0
    for ch in digits15:
        total = (total + int(ch)) * 2
    result = (12 - total % 11) % 11
    return ("X" if result == 10 else str(result)) == check.upper()


def normalise_orcid(raw: str | None) -> str | None:
    """Any accepted spelling of an ORCID iD (URL, no dashes, lower-case x) -> 0000-0000-0000-000X; None if invalid."""
    m = _ORCID.match((raw or "").strip())
    if not m:
        return None
    digits = "".join(m.groups())
    if not orcid_checksum_ok(digits[:15], digits[15]):
        return None
    d = digits.upper()
    return f"{d[:4]}-{d[4:8]}-{d[8:12]}-{d[12:]}"


def normalise_author(raw: str | None) -> str | None:
    m = _AUTHOR.match((raw or "").strip())
    return m.group(1) if m else None


def is_canonical_orcid(value: str) -> bool:
    return bool(_ORCID_CANON.match(value or "")) and orcid_checksum_ok(value.replace("-", "")[:15], value[-1])


def is_canonical_author(value: str) -> bool:
    return bool(_AUTHOR_CANON.match(value or ""))


def valid_other_account(source: str, value: str) -> bool:
    pattern = _OTHER.get(source)
    return pattern is None or bool(pattern.match(value or ""))
