"""E-mail address normalisation and validation (no third-party validator is installed; no DNS lookups).

Normal form: Unicode NFC, surrounding spaces removed, the whole address lower-cased, the domain in IDNA (ASCII)
form. Lower-casing the local part is what nearly every provider does in practice and stops one person joining
twice as Ada@ and ada@. Anything unusual (quotes, comments, IP literals, spaces, control characters) is refused:
a waitlist needs ordinary addresses only.
"""
from __future__ import annotations

import re
import unicodedata

MAX_LEN = 254
MAX_LOCAL = 64
_LOCAL = re.compile(r"^[a-z0-9!#$%&'*+/=?^_`{|}~-]+(\.[a-z0-9!#$%&'*+/=?^_`{|}~-]+)*$")
_LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")
_TLD = re.compile(r"^([a-z]{2,63}|xn--[a-z0-9-]{1,59})$")


class InvalidEmail(ValueError):
    pass


def normalise_email(raw: str) -> str:
    """The normal form of `raw`, or InvalidEmail. The message never repeats the address."""
    if not isinstance(raw, str):
        raise InvalidEmail("enter an e-mail address")
    s = unicodedata.normalize("NFC", raw).strip().lower()
    if not s or len(s) > MAX_LEN or any(c.isspace() or unicodedata.category(c)[0] == "C" for c in s):
        raise InvalidEmail("enter a valid e-mail address")
    if s.count("@") != 1:
        raise InvalidEmail("enter a valid e-mail address")
    local, domain = s.split("@")
    if not local or len(local) > MAX_LOCAL or not _LOCAL.match(local):
        raise InvalidEmail("enter a valid e-mail address")
    try:
        ascii_domain = domain.rstrip(".").encode("idna").decode("ascii") if domain else ""
    except UnicodeError:
        raise InvalidEmail("enter a valid e-mail address") from None
    labels = ascii_domain.split(".")
    if len(labels) < 2 or not all(_LABEL.match(x) for x in labels) or not _TLD.match(labels[-1]):
        raise InvalidEmail("enter a valid e-mail address")
    out = f"{local}@{ascii_domain}"
    if len(out) > MAX_LEN:
        raise InvalidEmail("enter a valid e-mail address")
    return out
