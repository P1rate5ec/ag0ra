"""Anti-phishing checks for the "Connect your AI" consent screen (audit N17).

Anyone can register an OAuth client (RFC 7591) or publish a client metadata document, so the name an app gives is a
claim, not an identity. The consent screen therefore shows the app's real identity (a verified domain for metadata
document clients, "unverified" for self-registered ones), where the member is sent back to, and warnings; a client may
not call itself Agora; names are cleaned of control and direction-override characters. Approval is never automatic.
"""
from __future__ import annotations

from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import OAuthClient, OAuthGrant


def clean_client_name(value: object) -> str:
    """Printable, single-line, at most 80 characters (no control or bidi characters that could disguise the name)."""
    text = "".join(ch for ch in str(value or "") if ch.isprintable() and ch not in "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
    return " ".join(text.split())[:80]


def impersonates_agora(name: str) -> bool:
    """A client may not present itself as Agora (anti-phishing, audit N17): letters only, common look-alikes folded."""
    folded = "".join(ch for ch in name.lower().translate(str.maketrans("0@41|!", "oaaiil")) if ch.isalpha())
    return "agora" in folded


def warnings_for(db: Session, client: OAuthClient, redirect_host: str, owner_id: str | None) -> list[dict]:
    """What the consent screen must say before the member decides (audit N17: consent phishing)."""
    out: list[dict] = []
    client_host = urlparse(client.client_id).hostname if client.kind == "cimd" else None
    if client.kind != "cimd":
        out.append({"code": "unverified", "text": "This app registered itself. Agora cannot confirm who made it or that "
                    "its name is true. Only continue if you started connecting it yourself just now."})
    if client_host and redirect_host and redirect_host != client_host and not redirect_host.endswith("." + client_host):
        out.append({"code": "redirect_mismatch", "text": f"After you choose you go to {redirect_host}, not to {client_host}, "
                    "the site that identifies this app."})
    if owner_id and db.execute(select(OAuthGrant.id).where(OAuthGrant.owner_id == owner_id,
                                                         OAuthGrant.client_id == client.client_id)).first() is None:
        out.append({"code": "new_app", "text": "You have not connected this app before."})
    return out
