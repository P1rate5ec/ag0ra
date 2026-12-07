"""Outgoing webhook delivery to third-party bots: URL checks, HMAC signing, and a client with a fake for tests."""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import socket
import time
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import urlparse

from agora.core.errors import BadRequest

MAX_REPLY_CHARS = 4000


def sign(secret: str, timestamp: str, body: bytes) -> str:
    mac = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return "sha256=" + mac


def verify(secret: str, timestamp: str, body: bytes, signature: str) -> bool:
    return hmac.compare_digest(sign(secret, timestamp, body), signature)


_BLOCKED_NETS = tuple(ipaddress.ip_network(n) for n in (
    "100.64.0.0/10", "192.0.0.0/24", "198.18.0.0/15", "240.0.0.0/4", "64:ff9b::/96", "64:ff9b:1::/48",
    "0.0.0.0/8", "169.254.0.0/16", "2001:db8::/32", "fec0::/10"))


def _is_public_ip(ip: str) -> bool:
    a = ipaddress.ip_address(ip.split("%")[0])
    if isinstance(a, ipaddress.IPv6Address) and a.ipv4_mapped is not None:
        a = a.ipv4_mapped
    if any(a in n for n in _BLOCKED_NETS if n.version == a.version):
        return False
    return not (a.is_private or a.is_loopback or a.is_link_local or a.is_reserved or a.is_multicast
                or a.is_unspecified)


def validate_webhook_url(url: str) -> str:
    """Registration-time check: https only, no credentials, no internal hosts (SSRF)."""
    u = urlparse(url)
    if u.scheme != "https":
        raise BadRequest("webhook_url must be https")
    host = (u.hostname or "").lower()
    if not host or u.username or u.password:
        raise BadRequest("invalid webhook_url")
    if host == "localhost" or host.endswith((".local", ".internal", ".localhost")):
        raise BadRequest("webhook_url must be a public host")
    try:
        if not _is_public_ip(host):
            raise BadRequest("webhook_url must be a public host")
    except ValueError:
        pass  # a hostname; resolved and re-checked at delivery time
    return url


def _default_resolver(host: str) -> list[str]:
    return [i[4][0] for i in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)]


def resolve_public(host: str, resolver: Any = None) -> str | None:
    """Resolve once; return the first address only if EVERY resolved address is public, else None."""
    try:
        ips = (resolver or _default_resolver)(host)
    except OSError:
        return None
    if not ips or not all(_is_public_ip(i) for i in ips):
        return None
    return ips[0]


def resolves_public(host: str) -> bool:
    return resolve_public(host) is not None


class WebhookClient(Protocol):
    def post(self, url: str, body: bytes, headers: dict[str, str]) -> dict[str, Any] | None:
        """Returns the parsed JSON reply, or None. Never raises."""
        ...


MAX_RESPONSE_BYTES = 64_000
TOTAL_TIMEOUT = 5.0


class HttpWebhookClient:
    """Real client: https only (port 443 unless allow-listed), resolve once and validate every address, connect
    to the validated IP (Host header and SNI keep the hostname, certificate verification on), no redirects,
    streamed body with a hard byte cap and a total deadline."""

    def __init__(self, resolver: Any = None, transport: Any = None, allowed_ports: tuple[int, ...] = (443,)) -> None:
        self.resolver = resolver
        self.transport = transport
        self.allowed_ports = allowed_ports

    def post(self, url: str, body: bytes, headers: dict[str, str]) -> dict[str, Any] | None:
        import httpx

        try:
            u = urlparse(url)
            host = u.hostname or ""
            port = u.port or 443
            if u.scheme != "https" or not host or u.username or u.password or port not in self.allowed_ports:
                return None
            try:
                ipaddress.ip_address(host)
                ips = [host]
            except ValueError:
                ips = None
            ip = host if ips and _is_public_ip(host) else (None if ips else resolve_public(host, self.resolver))
            if ip is None:
                return None
            ip_host = f"[{ip}]" if ":" in ip else ip
            target = f"https://{ip_host}:{port}{u.path or '/'}" + (f"?{u.query}" if u.query else "")
            hdrs = {**headers, "Content-Type": "application/json", "Host": host if port == 443 else f"{host}:{port}"}
            deadline = time.monotonic() + TOTAL_TIMEOUT
            with httpx.Client(transport=self.transport, timeout=TOTAL_TIMEOUT, follow_redirects=False,
                              trust_env=False) as c, c.stream("POST", target, content=body, headers=hdrs,
                                                              extensions={"sni_hostname": host}) as r:
                if r.status_code != 200:
                    return None
                buf = bytearray()
                for chunk in r.iter_bytes():
                    buf += chunk
                    if len(buf) > MAX_RESPONSE_BYTES or time.monotonic() > deadline:
                        return None
            data = json.loads(bytes(buf))
            return data if isinstance(data, dict) else None
        except Exception:  # noqa: BLE001
            return None


@dataclass
class FakeWebhookClient:
    reply: dict[str, Any] | None = None
    sent: list[tuple[str, bytes, dict[str, str]]] = field(default_factory=list)

    def post(self, url: str, body: bytes, headers: dict[str, str]) -> dict[str, Any] | None:
        self.sent.append((url, body, headers))
        return self.reply


_client: WebhookClient | None = None


def get_webhook_client() -> WebhookClient:
    global _client
    if _client is None:
        _client = HttpWebhookClient()
    return _client


def set_webhook_client(c: WebhookClient | None) -> None:
    global _client
    _client = c


def deliver(client: WebhookClient, url: str, secret: str, payload: dict[str, Any]) -> dict[str, Any] | None:
    body = json.dumps(payload, separators=(",", ":"), default=str).encode()
    ts = str(int(time.time()))
    return client.post(url, body, {"X-Agora-Timestamp": ts, "X-Agora-Signature": sign(secret, ts, body),
                                   "User-Agent": "Agora-Bot-Gateway/1"})
