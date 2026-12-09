"""Waitlist settings, read from AGORA_WAITLIST_* environment variables (module-local, like other module tunables;
core Settings is left alone). Defaults: the waitlist is CLOSED and e-mail goes to the in-memory fake.

In production the waitlist only opens when the CASL sender identity (legal name, postal address, contact), a real
e-mail relay with an explicit sender address, an https web address and the lawyer's review of the Privacy-policy
section are all in place: `problems()` lists what is missing, and the service then answers "not open yet" exactly as
if AGORA_WAITLIST_OPEN were off. Those values are blanks only the owner can fill (docs/NEEDS_HUMAN.md).
"""
from __future__ import annotations

import ipaddress
import os
import re
from email.utils import parseaddr

from pydantic_settings import BaseSettings, SettingsConfigDict

from agora.core.config import get_settings


class WaitlistSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AGORA_WAITLIST_", extra="ignore")

    open: bool = False  # AGORA_WAITLIST_OPEN=true accepts new sign-ups (confirm and unsubscribe always work)
    # CASL sender identity, shown next to the consent box and in every e-mail. Owner-only blanks.
    sender_name: str = ""  # legal name of the person or company sending (AGORA_WAITLIST_SENDER_NAME)
    sender_address: str = ""  # postal (mailing) address (AGORA_WAITLIST_SENDER_ADDRESS)
    sender_contact: str = ""  # e-mail address or web page for questions; empty = the web app's /contact page
    email: str = "fake"  # fake | smtp (smtp also needs AGORA_SMTP_HOST, shared with the notifications e-mail)
    pending_days: int = 14  # an unconfirmed address and its link are deleted after this many days
    join_per_minute: int = 5  # joins per minute per network prefix (shared limiter; 0 disables)
    join_per_minute_per_address: int = 2  # joins per minute for one address (0 disables)
    # AGORA_WAITLIST_PRIVACY_REVIEWED=1: a lawyer reviewed the waitlist section of the Privacy policy (production gate)
    privacy_reviewed: bool = False
    # A claim older than this with no recorded outcome belongs to a worker that stopped (jobs.recover_stale_claims).
    # Far above the longest possible send (every SMTP step has a 15 s timeout); never below 5 minutes.
    claim_stale_minutes: int = 15


def waitlist_settings() -> WaitlistSettings:
    return WaitlistSettings()


def web_url() -> str:
    from agora.core.meetings import web_url as core_web_url

    return core_web_url()


def sender_contact(s: WaitlistSettings) -> str:
    return s.sender_contact.strip() or f"{web_url()}/contact"


def real_email(s: WaitlistSettings) -> bool:
    return s.email.strip().lower() == "smtp" and bool(os.environ.get("AGORA_SMTP_HOST", "").strip())


# Names a relay or a sender domain can never have in production: this machine, and the reserved test names
# (RFC 2606 / RFC 6761 / RFC 6762), including any example.<tld>.
_RESERVED_SUFFIXES = (".localhost", ".invalid", ".test", ".example", ".local", ".internal", ".lan", ".home.arpa")
_HOSTNAME = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
_SENDER = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@([A-Za-z0-9-]{1,63}\.)+[A-Za-z]{2,63}$")


def _reserved(name: str) -> bool:
    n = name.lower().rstrip(".")
    return n == "localhost" or n.endswith(_RESERVED_SUFFIXES) or bool(re.search(r"(^|\.)example\.[a-z]+$", n))


def smtp_host_ok(host: str) -> bool:
    """A relay reachable over TLS with a certificate for its name: a dotted DNS name, not this machine, not a test name.
    IP literals are refused too (loopback, unspecified, or a public relay that should be named by its certificate)."""
    h = host.strip().lower()
    try:
        ipaddress.ip_address(h.strip("[]"))
        return False
    except ValueError:
        pass
    return bool(_HOSTNAME.match(h)) and not _reserved(h)


def smtp_from_ok(value: str) -> bool:
    """`AGORA_SMTP_FROM` as `Name <local@domain>` or `local@domain`, on a real domain, one line."""
    v = value.strip()
    if not v or "\r" in v or "\n" in v:
        return False
    _, addr = parseaddr(v)
    if not _SENDER.match(addr) or not (v == addr or v.endswith(f"<{addr}>")):
        return False
    return not _reserved(addr.rsplit("@", 1)[1])


def smtp_port() -> int | None:
    raw = os.environ.get("AGORA_SMTP_PORT", "").strip() or "587"
    try:
        port = int(raw)
    except ValueError:
        return None
    return port if 0 < port < 65536 else None


def sender_name_ok(name: str) -> bool:
    n = name.strip()
    return len(n) >= 3 and sum(c.isalpha() for c in n) >= 3


def sender_address_ok(address: str) -> bool:
    """Plausible postal address: at least 20 characters with letters and a digit (civic number, box or postal code)."""
    a = " ".join(address.split())
    return len(a) >= 20 and sum(c.isalpha() for c in a) >= 8 and any(c.isdigit() for c in a)


def mail_problems(s: WaitlistSettings | None = None) -> list[str]:
    """Why no waitlist e-mail may be sent in production (setting names only; never values). Empty elsewhere."""
    s = s or waitlist_settings()
    if not get_settings().is_production:
        return []
    out: list[str] = []
    if not real_email(s):
        out.append("AGORA_WAITLIST_EMAIL=smtp with AGORA_SMTP_HOST is not set (confirmations would not be sent)")
    elif not smtp_host_ok(os.environ.get("AGORA_SMTP_HOST", "")):
        out.append("AGORA_SMTP_HOST must be the DNS name of the operator's relay (not this machine, an IP address or "
                   "a reserved test name): mail is only sent over TLS with a verified certificate")
    if smtp_port() is None:
        out.append("AGORA_SMTP_PORT must be a port number (465 = implicit TLS, otherwise STARTTLS)")
    if not smtp_from_ok(os.environ.get("AGORA_SMTP_FROM", "")):
        out.append("AGORA_SMTP_FROM must be set explicitly to a sender on a real domain (for example "
                   "Agora <no-reply@your-domain>), not localhost or a reserved test domain")
    return out


def problems(s: WaitlistSettings | None = None) -> list[str]:
    """Why the waitlist may not open in production (setting names only; never values). Empty outside production."""
    s = s or waitlist_settings()
    if not get_settings().is_production:
        return []
    out: list[str] = []
    if not sender_name_ok(s.sender_name):
        out.append("AGORA_WAITLIST_SENDER_NAME (legal sender name, at least 3 letters) is not set")
    if not sender_address_ok(s.sender_address):
        out.append("AGORA_WAITLIST_SENDER_ADDRESS (full postal address, at least 20 characters with a civic number, "
                   "box or postal code) is not set")
    out += mail_problems(s)
    url = web_url()
    if not url.startswith("https://") or "localhost" in url or "127.0.0.1" in url:
        out.append("AGORA_WEB_URL must be the public https address of the web app (links in e-mails)")
    if not s.privacy_reviewed:
        out.append("AGORA_WAITLIST_PRIVACY_REVIEWED=1 is not set (a lawyer must review the waitlist section of the "
                   "Privacy policy first; docs/NEEDS_HUMAN.md)")
    return out


def is_open(s: WaitlistSettings | None = None) -> bool:
    s = s or waitlist_settings()
    return bool(s.open) and not problems(s)
