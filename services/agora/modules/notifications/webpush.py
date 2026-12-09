"""Web Push (browser notifications): VAPID (RFC 8292) + aes128gcm payload encryption (RFC 8291), with `cryptography`.

A browser subscription is stored in `notifications_devices` with platform "web"; its token is the subscription JSON
`{"endpoint": ..., "keys": {"auth": ..., "p256dh": ...}}` (sorted keys, so "endpoint" comes first and a LIKE prefix
finds it). Endpoints must be https on a known browser push service (no SSRF through a made-up endpoint).

Env: AGORA_WEBPUSH_VAPID_PUBLIC_KEY (base64url, 65-byte uncompressed point; derived from the private key when
empty), AGORA_WEBPUSH_VAPID_PRIVATE_KEY (base64url 32-byte scalar as `web-push generate-vapid-keys` prints, or PEM),
AGORA_WEBPUSH_SUBJECT (mailto: or https: contact), AGORA_WEBPUSH_ALLOWED_HOSTS (optional, comma-separated extra hosts).
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import struct
import time
from collections.abc import Callable
from urllib.parse import urlparse

import jwt
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .providers import (
    PERMANENT,
    TRANSIENT,
    UNREGISTERED,
    HttpRequest,
    PushMessage,
    PushProvider,
    SendResult,
    Transport,
)

PUSH_HOSTS = ("fcm.googleapis.com", "updates.push.services.mozilla.com", "push.services.mozilla.com",
              "web.push.apple.com")
PUSH_SUFFIXES = (".notify.windows.com", ".push.apple.com")
RECORD_SIZE = 4096
GENERIC_BODY = "Open Agora to see it."


def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def b64u_dec(text: str) -> bytes:
    text = text.strip()
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class SubscriptionError(ValueError):
    pass


def _allowed_host(host: str) -> bool:
    extra = tuple(h.strip().lower() for h in os.environ.get("AGORA_WEBPUSH_ALLOWED_HOSTS", "").split(",") if h.strip())
    host = host.lower()
    return host in PUSH_HOSTS or host in extra or host.endswith(PUSH_SUFFIXES)


def normalize_subscription(sub: dict) -> str:
    """Validate a browser PushSubscription (toJSON shape) and return the token string stored for it."""
    endpoint = str(sub.get("endpoint") or "")
    keys = sub.get("keys") or {}
    u = urlparse(endpoint)
    if u.scheme != "https" or not u.hostname or u.port not in (None, 443) or u.username or u.password:
        raise SubscriptionError("endpoint must be an https push service address")
    if not _allowed_host(u.hostname):
        raise SubscriptionError("endpoint is not a known browser push service")
    try:
        p256dh, auth = b64u_dec(str(keys.get("p256dh") or "")), b64u_dec(str(keys.get("auth") or ""))
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), p256dh)
    except Exception as exc:
        raise SubscriptionError("subscription keys are not valid") from exc
    if len(p256dh) != 65 or len(auth) != 16:
        raise SubscriptionError("subscription keys are not valid")
    token = json.dumps({"endpoint": endpoint, "keys": {"auth": b64u(auth), "p256dh": b64u(p256dh)}},
                       sort_keys=True, separators=(",", ":"))
    if len(token) > 4096:
        raise SubscriptionError("subscription is too long")
    return token


def endpoint_prefix(endpoint: str) -> str:
    """The start of the stored token for `endpoint` (for LIKE lookups)."""
    return json.dumps({"endpoint": endpoint}, separators=(",", ":"))[:-1] + ","


def encrypt(plaintext: bytes, p256dh: bytes, auth: bytes, salt: bytes | None = None,
            server_key: ec.EllipticCurvePrivateKey | None = None) -> bytes:
    """RFC 8291 message encryption with the aes128gcm content coding (RFC 8188), one record."""
    salt = salt or secrets.token_bytes(16)
    server_key = server_key or ec.generate_private_key(ec.SECP256R1())
    as_public = server_key.public_key().public_bytes(serialization.Encoding.X962,
                                                     serialization.PublicFormat.UncompressedPoint)
    ua_public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), p256dh)
    ecdh = server_key.exchange(ec.ECDH(), ua_public)
    ikm = HKDF(hashes.SHA256(), 32, auth, b"WebPush: info\x00" + p256dh + as_public).derive(ecdh)
    cek = HKDF(hashes.SHA256(), 16, salt, b"Content-Encoding: aes128gcm\x00").derive(ikm)
    nonce = HKDF(hashes.SHA256(), 12, salt, b"Content-Encoding: nonce\x00").derive(ikm)
    if len(plaintext) > RECORD_SIZE - 86 - 17:  # push services accept at most 4096 bytes in all
        raise ValueError("payload too large for one record")
    body = AESGCM(cek).encrypt(nonce, plaintext + b"\x02", None)
    return salt + struct.pack("!IB", RECORD_SIZE, len(as_public)) + as_public + body


def load_private_key(value: str) -> ec.EllipticCurvePrivateKey:
    value = value.strip()
    if value.startswith("-----BEGIN"):
        key = serialization.load_pem_private_key(value.encode(), password=None)
        if not isinstance(key, ec.EllipticCurvePrivateKey):
            raise ValueError("VAPID key must be an EC P-256 key")
        return key
    return ec.derive_private_key(int.from_bytes(b64u_dec(value), "big"), ec.SECP256R1())


def public_key_b64(key: ec.EllipticCurvePrivateKey) -> str:
    return b64u(key.public_key().public_bytes(serialization.Encoding.X962,
                                              serialization.PublicFormat.UncompressedPoint))


class WebPushProvider(PushProvider):
    """Sends to a browser push service. Without VAPID keys every send is a permanent, non-pruning failure."""

    name = "webpush"

    def __init__(self, private_key: ec.EllipticCurvePrivateKey | None = None, subject: str = "",
                 transport: Transport | None = None, clock: Callable[[], float] = time.time, ttl: int = 86400) -> None:
        self.key, self.subject, self.transport, self.clock, self.ttl = private_key, subject, transport, clock, ttl
        self.public_key = public_key_b64(private_key) if private_key else ""

    def vapid_header(self, endpoint: str) -> str:
        assert self.key is not None
        u = urlparse(endpoint)
        claims = {"aud": f"{u.scheme}://{u.netloc}", "exp": int(self.clock()) + 12 * 3600,
                  "sub": self.subject or "mailto:admin@localhost"}
        token = jwt.encode(claims, self.key, algorithm="ES256")
        return f"vapid t={token}, k={self.public_key}"

    @staticmethod
    def payload(msg: PushMessage) -> bytes:
        out = {"title": msg.title or "Agora", "body": msg.body or GENERIC_BODY, **msg.data}
        return json.dumps(out, separators=(",", ":")).encode()

    def send(self, token: str, msg: PushMessage) -> SendResult:
        if self.key is None or self.transport is None:
            return SendResult(PERMANENT, "web push not configured")
        try:
            sub = json.loads(token)
            normalize_subscription(sub)  # re-check the host before any request
            body = encrypt(self.payload(msg), b64u_dec(sub["keys"]["p256dh"]), b64u_dec(sub["keys"]["auth"]))
        except (ValueError, KeyError, TypeError):
            return SendResult(UNREGISTERED, "bad subscription")
        headers = {"authorization": self.vapid_header(sub["endpoint"]), "ttl": str(self.ttl), "urgency": "normal",
                   "content-encoding": "aes128gcm", "content-type": "application/octet-stream"}
        if msg.collapse_id:  # RFC 8030 Topic (<= 32 base64url chars): a resend replaces the queued copy
            headers["topic"] = b64u(hashlib.sha256(msg.collapse_id.encode()).digest()[:24])
        req = HttpRequest("POST", sub["endpoint"], headers, body)
        try:
            resp = self.transport(req)
        except Exception as exc:  # noqa: BLE001
            return SendResult(TRANSIENT, f"transport: {type(exc).__name__}")
        if resp.status in (200, 201, 202):
            return SendResult("ok")
        if resp.status in (404, 410):
            return SendResult(UNREGISTERED, str(resp.status))
        if resp.status in (429, 500, 502, 503, 504):
            return SendResult(TRANSIENT, str(resp.status))
        return SendResult(PERMANENT, str(resp.status))


def from_env(transport_factory: Callable[[], Transport]) -> WebPushProvider:
    priv = os.environ.get("AGORA_WEBPUSH_VAPID_PRIVATE_KEY", "")
    if not priv:
        return WebPushProvider()
    key = load_private_key(priv)
    return WebPushProvider(key, os.environ.get("AGORA_WEBPUSH_SUBJECT", ""), transport_factory())


def configured_public_key() -> str:
    """The VAPID public key browsers need for `pushManager.subscribe` ("" when web push is not configured)."""
    pub = os.environ.get("AGORA_WEBPUSH_VAPID_PUBLIC_KEY", "").strip()
    if pub:
        return pub
    priv = os.environ.get("AGORA_WEBPUSH_VAPID_PRIVATE_KEY", "")
    try:
        return public_key_b64(load_private_key(priv)) if priv else ""
    except ValueError:
        return ""
