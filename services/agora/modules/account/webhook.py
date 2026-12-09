"""Keycloak events webhook authentication (audit M14).

The webhook has its OWN secret, AGORA_KEYCLOAK_WEBHOOK_SECRET (never the shared internal secret in production).
Each request carries:
  X-Agora-Timestamp: <unix seconds>
  X-Agora-Signature: sha256=<hex HMAC-SHA256(secret, "<timestamp>." + raw body)>
The timestamp must be within 5 minutes of the server clock; the compare is constant-time. Optional source allow-list:
AGORA_KEYCLOAK_WEBHOOK_ALLOWED_IPS (comma-separated IPs or CIDRs; empty = any source). Each signed call is accepted
once (`remember`: a digest of timestamp + signature is kept for the window; a replay gets 409).
Outside production, an unset dedicated secret falls back to AGORA_INTERNAL_WEBHOOK_SECRET as the HMAC key (dev and
tests only); in production an unset secret refuses every call (503) until it is configured.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import os
import time

from sqlalchemy.orm import Session

WINDOW_SECONDS = 300
TS_HEADER, SIG_HEADER = "X-Agora-Timestamp", "X-Agora-Signature"


class WebhookAuthError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status, self.detail = status, detail


def webhook_secret() -> str:
    from agora.core.config import get_settings

    own = os.environ.get("AGORA_KEYCLOAK_WEBHOOK_SECRET", "").strip()
    if own:
        return own
    s = get_settings()
    return "" if s.env == "production" else s.internal_webhook_secret


def sign(body: bytes, secret: str | None = None, ts: int | None = None) -> dict[str, str]:
    """Headers for a signed call (tests, scripts, and the reference for the Keycloak-side listener)."""
    ts = int(time.time()) if ts is None else ts
    key = (secret if secret is not None else webhook_secret()).encode()
    mac = hmac.new(key, f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    return {TS_HEADER: str(ts), SIG_HEADER: f"sha256={mac}"}


def _ip_allowed(ip: str | None) -> bool:
    raw = os.environ.get("AGORA_KEYCLOAK_WEBHOOK_ALLOWED_IPS", "").strip()
    if not raw:
        return True
    try:
        addr = ipaddress.ip_address(ip or "")
    except ValueError:
        return False
    for part in (p.strip() for p in raw.split(",")):
        if not part:
            continue
        try:
            if addr in ipaddress.ip_network(part, strict=False):
                return True
        except ValueError:
            continue
    return False


def verify(body: bytes, timestamp: str | None, signature: str | None, client_ip: str | None,
           now: float | None = None) -> None:
    """Raise WebhookAuthError unless the call is signed with the webhook secret, fresh, and from an allowed source."""
    secret = webhook_secret()
    if not secret:
        raise WebhookAuthError(503, "webhook not configured")
    if not _ip_allowed(client_ip):
        raise WebhookAuthError(403, "source not allowed")
    if not timestamp or not signature:
        raise WebhookAuthError(401, "signature required")
    try:
        ts = int(timestamp)
    except ValueError as exc:
        raise WebhookAuthError(401, "bad timestamp") from exc
    if abs((time.time() if now is None else now) - ts) > WINDOW_SECONDS:
        raise WebhookAuthError(401, "stale timestamp")
    expected = sign(body, secret, ts)[SIG_HEADER]
    if not hmac.compare_digest(expected.encode(), signature.strip().encode()):
        raise WebhookAuthError(401, "bad signature")


def remember(db: Session, timestamp: str | None, signature: str | None, now: float | None = None) -> None:
    """Replay guard (review safety #9): call right after `verify`. A signed call (timestamp + signature) is accepted
    once; the same call again within the freshness window raises 409. Digests older than twice the window are
    purged. Concurrent duplicates: the unique digest lets exactly one through."""
    from datetime import UTC, datetime

    from sqlalchemy import delete
    from sqlalchemy.exc import IntegrityError

    from .models import AccountWebhookReplay

    t = time.time() if now is None else now
    digest = hashlib.sha256(f"{timestamp}|{(signature or '').strip().lower()}".encode()).hexdigest()
    db.execute(delete(AccountWebhookReplay).where(
        AccountWebhookReplay.seen_at < datetime.fromtimestamp(t - 2 * WINDOW_SECONDS, UTC)))
    try:
        with db.begin_nested():
            db.add(AccountWebhookReplay(digest=digest, seen_at=datetime.fromtimestamp(t, UTC)))
            db.flush()
    except IntegrityError as exc:
        raise WebhookAuthError(409, "replayed call") from exc
