"""Fetch OAuth Client ID Metadata Documents (an AI app identifies itself with an https URL that serves its metadata).

The fetch is SSRF-guarded and has no DNS time-of-check/time-of-use gap: the host is resolved ONCE, every address is
checked (no private, loopback, link-local, multicast, reserved, unspecified, CGNAT, ULA, or IPv4-mapped / 6to4 / NAT64
/ Teredo forms of those), and the connection goes to that validated IP while TLS still verifies the certificate for
the original host name (SNI + hostname check). If AGORA_EGRESS_PROXY is set, the fetch goes through that controlled
proxy instead (it resolves and enforces egress policy). https on port 443 only, no redirects, 5 s per I/O step and
a 10 s wall-clock deadline over the WHOLE exchange (DNS, connect, TLS, headers, body: the fetch runs in a worker thread
and is abandoned, its client closed, when the deadline passes), at most MAX_CONCURRENT fetches at once (a further
request fails fast with `Busy` instead of queueing), 64 KB cap. Tests swap the fetcher with `set_fetcher`, or the resolver/transport with `set_resolver` /
`set_transport`, so nothing touches the network.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import os
import socket
import threading
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

import httpx

log = logging.getLogger("agora.byoagent.cimd")

MAX_BYTES = 64 * 1024
TIMEOUT_S = 5.0
DEADLINE_S = 10.0
MAX_CONCURRENT = 8
Fetcher = Callable[[str], dict[str, Any] | None]
Resolver = Callable[[str, int], list[str]]

_CGNAT = ipaddress.ip_network("100.64.0.0/10")
_NAT64 = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48"))
_SIXTOFOUR = ipaddress.ip_network("2002::/16")


class Busy(Exception):
    """Every CIMD fetch slot is taken (a slow or hostile metadata host must not tie up the server): try again later."""


_slots = threading.BoundedSemaphore(MAX_CONCURRENT)
_live_clients: dict[int, httpx.Client] = {}  # worker thread id -> its client, so a timed-out fetch can be aborted
_live_lock = threading.Lock()


def is_cimd_client_id(client_id: str) -> bool:
    u = urlparse(client_id)
    return u.scheme == "https" and bool(u.hostname) and u.path not in ("", "/") and not u.fragment and len(client_id) <= 500


def ip_allowed(addr: str) -> bool:
    """True only for a globally routable unicast address (embedded IPv4 in IPv6 forms is checked as IPv4)."""
    try:
        ip = ipaddress.ip_address(addr.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return ip_allowed(str(ip.ipv4_mapped))
        if ip in _SIXTOFOUR:
            return ip.sixtofour is not None and ip_allowed(str(ip.sixtofour))
        if any(ip in n for n in _NAT64):
            return ip_allowed(str(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)))
        if ip.teredo is not None:
            return False
        if ip.is_site_local:  # fec0::/10, deprecated but still routed inside some networks; Python calls it global
            return False
    if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified
            or not ip.is_global):
        return False
    return not (isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT)


def _system_resolve(host: str, port: int) -> list[str]:
    return [str(info[4][0]) for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)]


_resolver: Resolver = _system_resolve
_transport: httpx.BaseTransport | None = None


def set_resolver(r: Resolver | None) -> None:
    global _resolver
    _resolver = r or _system_resolve


def set_transport(t: httpx.BaseTransport | None) -> None:
    """Tests: replace the network transport (e.g. httpx.MockTransport). The pinning logic still runs."""
    global _transport
    _transport = t


def _pinned_ip(host: str) -> str | None:
    """Resolve once; every address must be allowed (a mixed answer is refused); return the one to connect to."""
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        return str(literal) if ip_allowed(str(literal)) else None
    try:
        addrs = _resolver(host, 443)
    except OSError:
        return None
    if not addrs or not all(ip_allowed(a) for a in addrs):
        return None
    return addrs[0]


def _default_fetch(url: str) -> dict[str, Any] | None:
    u = urlparse(url)
    if u.scheme != "https" or (u.port not in (None, 443)) or not u.hostname or u.username or u.password:
        return None
    host = u.hostname
    proxy = os.environ.get("AGORA_EGRESS_PROXY", "").strip() or None
    headers = {"Accept": "application/json", "Accept-Encoding": "identity", "Host": host}
    extensions: dict[str, Any] = {}
    target = url
    if proxy is None:
        ip = _pinned_ip(host)
        if ip is None:
            return None
        netloc = f"[{ip}]" if ":" in ip else ip
        target = u._replace(netloc=netloc, fragment="").geturl()
        extensions["sni_hostname"] = host  # TLS: SNI and certificate hostname check use the original host
    elif _literal_blocked(host):
        return None
    start = time.monotonic()
    try:
        with httpx.Client(transport=_transport, proxy=None if _transport else proxy, timeout=TIMEOUT_S,
                          follow_redirects=False, trust_env=False) as c:
            with _live_lock:
                _live_clients[threading.get_ident()] = c
            req = c.build_request("GET", target, headers=headers, extensions=extensions)
            r = c.send(req, stream=True)
            try:
                if r.status_code != 200:  # includes every 3xx: redirects are never followed
                    return None
                if int(r.headers.get("content-length") or 0) > MAX_BYTES:
                    return None
                if r.headers.get("content-encoding", "identity").lower() != "identity":
                    return None  # no decompression: a small gzip body could expand far past the cap
                body = b""
                for chunk in r.iter_bytes():  # identity only (checked above), so no decoding happens
                    body += chunk
                    if len(body) > MAX_BYTES or time.monotonic() - start > DEADLINE_S:
                        return None
            finally:
                r.close()
    except (httpx.HTTPError, ValueError, RuntimeError):  # RuntimeError: client closed under us by the deadline
        return None
    finally:
        with _live_lock:
            _live_clients.pop(threading.get_ident(), None)
    try:
        doc = json.loads(body)
    except ValueError:
        return None
    return doc if isinstance(doc, dict) else None


def _literal_blocked(host: str) -> bool:
    try:
        return not ip_allowed(str(ipaddress.ip_address(host)))
    except ValueError:
        return False


_fetcher: Fetcher = _default_fetch


def set_fetcher(f: Fetcher | None) -> None:
    global _fetcher
    _fetcher = f or _default_fetch


def _abort(ident: int | None) -> None:
    with _live_lock:
        c = _live_clients.pop(ident, None) if ident is not None else None
    if c is not None:
        try:
            c.close()  # closes the pooled sockets, so a read blocked in the worker fails promptly
        except Exception:  # best effort; the worker still ends at its own per-read timeout
            log.debug("cimd: closing a timed-out fetch failed", exc_info=True)


def _bounded_fetch(url: str) -> dict[str, Any] | None:
    """Run the fetcher with a hard wall-clock deadline and a concurrency cap. The slot is released when the worker
    really ends (not when the caller gives up), so abandoned slow fetches still count against the cap."""
    if not _slots.acquire(blocking=False):
        raise Busy("too many client metadata fetches in progress")
    box: dict[str, Any] = {}
    done = threading.Event()

    def run() -> None:
        try:
            box["doc"] = _fetcher(url)
        except Exception:  # noqa: BLE001 - any failure is just "no document"
            box["doc"] = None
        finally:
            _slots.release()
            done.set()

    t = threading.Thread(target=run, name="cimd-fetch", daemon=True)
    t.start()
    if not done.wait(DEADLINE_S):
        _abort(t.ident)
        return None
    return box.get("doc")


def fetch(client_id: str) -> dict[str, Any] | None:
    """The validated document, or None. The document's client_id must equal the URL exactly and list redirect_uris.
    Raises Busy when MAX_CONCURRENT fetches are already running."""
    if not is_cimd_client_id(client_id):
        return None
    doc = _bounded_fetch(client_id)
    if not doc or doc.get("client_id") != client_id:
        return None
    uris = doc.get("redirect_uris")
    if not isinstance(uris, list) or not uris or not all(isinstance(x, str) for x in uris):
        return None
    if doc.get("token_endpoint_auth_method", "none") != "none":
        return None  # Agora only serves public clients (PKCE); no client secrets or private_key_jwt
    return doc
