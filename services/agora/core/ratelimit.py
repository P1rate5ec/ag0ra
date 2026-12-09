"""Rate limits (audit H6; review findings 4 and 5), used by the HTTP middleware in agora.core.http."""
from __future__ import annotations

import logging
import os
import re
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any

from .config import Settings

log = logging.getLogger("agora.http")


# ---- rate limits (audit H6) ------------------------------------------------------------------------------------
# Three limits, each a one-minute window:
#   ip    every request, by client IP (uvicorn runs with --proxy-headers, so behind Caddy this is the real client),
#         AGORA_IP_RATE_LIMIT_PER_MINUTE (default 600)
#   anon  requests that carry no plausible credential (no Authorization header, or one that is not a dev token or a
#         structurally valid JWT), by client IP: settings.anon_rate_limit_per_minute (AGORA_ANON_RATE_LIMIT_PER_MINUTE,
#         default 120). A junk Authorization header no longer skips it.
#   user  per signed-in member, applied by the auth dependency after the token is verified,
#         AGORA_USER_RATE_LIMIT_PER_MINUTE (default 600)
# 0 disables a limit. With AGORA_REDIS_URL set the counters are shared across processes (fixed window in Redis);
# AGORA_RATE_LIMIT_REDIS=0 keeps them in-process. If Redis fails, the in-process limiter answers.
DEFAULT_IP_PER_MINUTE = 600
DEFAULT_USER_PER_MINUTE = 600
DEFAULT_WEBHOOK_PER_MINUTE = 3000
# Server-to-server webhooks that verify a signature or shared secret in the route (chat engine outgoing webhook, feed
# engine, Keycloak events, the chat push relay, payment and card providers). The engines post from one IP, so these
# paths are not counted as anonymous or per-IP traffic; they have their own per-IP limit (AGORA_WEBHOOK_RATE_LIMIT_
# PER_MINUTE, default 3000), and every call the route REJECTS (400/401/403: bad signature, secret or body) counts
# against `webhook_fail` (the anonymous limit, per IP): an IP that used it up gets 429 on webhook paths for the rest
# of the minute, so unsigned floods are still capped at the anonymous rate (review finding 5).
WEBHOOK_PATHS = re.compile(r"^/v1/(bridge/(zulip|mastodon)/events|account/keycloak/events|notifications/relay/zulip"
                           r"|payments/webhooks/[^/]+|escrow/webhooks/card)/?$")
WEBHOOK_REJECTED = (400, 401, 403)


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


class AnonRateLimiter:
    """Sliding one-minute window per key, in process. Keys whose window is empty are evicted, and a full sweep runs
    whenever the map grows past `max_keys`, so the map cannot grow without bound."""

    def __init__(self, per_minute: int, max_keys: int = 50_000) -> None:
        self.per_minute = per_minute
        self.max_keys = max_keys
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def __len__(self) -> int:
        return len(self._hits)

    def _sweep(self, now: float) -> None:
        for key in list(self._hits):
            q = self._hits[key]
            while q and q[0] <= now - 60:
                q.popleft()
            if not q:
                del self._hits[key]

    def allow(self, key: str, now: float | None = None) -> bool:
        if self.per_minute <= 0:
            return True
        now = time.monotonic() if now is None else now
        with self._lock:
            q = self._hits.get(key)
            if q is not None:
                while q and q[0] <= now - 60:
                    q.popleft()
            if q is None or not q:
                if len(self._hits) >= self.max_keys:
                    self._sweep(now)
                q = self._hits[key] = deque()
            if len(q) >= self.per_minute:
                return False
            q.append(now)
            return True

    def blocked(self, key: str, now: float | None = None) -> bool:
        """True when `key` has used up its window (reads only; counts nothing)."""
        if self.per_minute <= 0:
            return False
        now = time.monotonic() if now is None else now
        with self._lock:
            q = self._hits.get(key)
            return q is not None and sum(1 for t in q if t > now - 60) >= self.per_minute


class RedisRateLimiter:
    """Fixed one-minute window shared by every process (INCR + EXPIRE). Falls back to `fallback` when Redis fails.

    Circuit breaker (review finding 4): a failed call, or one slower than SLOW_SECONDS, opens the circuit for
    OPEN_SECONDS; while it is open the in-process fallback answers without touching Redis, so a slow or dead Redis
    costs at most one socket timeout per OPEN_SECONDS per process. The middleware calls Redis limiters through a
    worker thread (`allow_async`), never on the event loop."""

    SLOW_SECONDS = 0.1
    OPEN_SECONDS = 30.0

    def __init__(self, client: Any, scope: str, per_minute: int, fallback: AnonRateLimiter) -> None:
        self.client, self.scope, self.per_minute, self.fallback = client, scope, per_minute, fallback
        self._open_until = 0.0
        self.trips = 0

    def circuit_open(self) -> bool:
        return time.monotonic() < self._open_until

    def _trip(self, why: str) -> None:
        if not self.circuit_open():
            self.trips += 1
            log.warning("rate limiter: redis %s, using the in-process limiter for %.0fs", why, self.OPEN_SECONDS)
        self._open_until = time.monotonic() + self.OPEN_SECONDS

    def _rkey(self, key: str, now: float | None) -> str:
        return f"agora:rl:{self.scope}:{int((time.time() if now is None else now) // 60)}:{key}"

    def allow(self, key: str, now: float | None = None) -> bool:
        if self.per_minute <= 0:
            return True
        if self.circuit_open():
            return self.fallback.allow(key)
        rkey = self._rkey(key, now)
        t0 = time.monotonic()
        try:
            pipe = self.client.pipeline()
            pipe.incr(rkey)
            pipe.expire(rkey, 120)
            count = int(pipe.execute()[0])
        except Exception as exc:  # noqa: BLE001 - Redis down: limit in process instead of failing open or closed
            self._trip(f"unavailable ({type(exc).__name__})")
            return self.fallback.allow(key)
        if time.monotonic() - t0 > self.SLOW_SECONDS:
            self._trip("slow")
        return count <= self.per_minute

    def blocked(self, key: str, now: float | None = None) -> bool:
        """True when `key` has used up this window (reads only; counts nothing)."""
        if self.per_minute <= 0:
            return False
        if self.circuit_open():
            return self.fallback.blocked(key)
        t0 = time.monotonic()
        try:
            raw = self.client.get(self._rkey(key, now))
        except Exception as exc:  # noqa: BLE001
            self._trip(f"unavailable ({type(exc).__name__})")
            return self.fallback.blocked(key)
        if time.monotonic() - t0 > self.SLOW_SECONDS:
            self._trip("slow")
        return int(raw or 0) >= self.per_minute


async def allow_async(limiter: Any, key: str) -> bool:
    """`limiter.allow(key)` from async code: an in-process limiter (or a Redis one with its circuit open) answers
    inline; a Redis call runs in the thread pool so a slow Redis never blocks the event loop (review finding 4)."""
    if isinstance(limiter, RedisRateLimiter) and limiter.per_minute > 0 and not limiter.circuit_open():
        from starlette.concurrency import run_in_threadpool

        return await run_in_threadpool(limiter.allow, key)
    return limiter.allow(key)


async def blocked_async(limiter: Any, key: str) -> bool:
    if isinstance(limiter, RedisRateLimiter) and limiter.per_minute > 0 and not limiter.circuit_open():
        from starlette.concurrency import run_in_threadpool

        return await run_in_threadpool(limiter.blocked, key)
    return limiter.blocked(key)


@dataclass
class RateLimits:
    ip: Any
    anon: Any
    user: Any
    webhook: Any = None  # signed engine/provider webhooks, by client IP (finding 5)
    webhook_fail: Any = None  # rejected webhook calls (bad signature), by client IP


def _redis_client(settings: Settings) -> Any:
    if not settings.redis_url or os.environ.get("AGORA_RATE_LIMIT_REDIS", "1").strip() in ("0", "false"):
        return None
    try:
        import redis

        return redis.Redis.from_url(settings.redis_url, socket_timeout=0.5, socket_connect_timeout=0.5)
    except Exception as exc:  # noqa: BLE001 - missing package or bad URL: in-process limits
        log.warning("rate limiter: no redis client (%s)", type(exc).__name__)
        return None


def build_rate_limits(settings: Settings, redis_client: Any = None) -> RateLimits:
    per = {"ip": _env_int("AGORA_IP_RATE_LIMIT_PER_MINUTE", DEFAULT_IP_PER_MINUTE),
           "anon": settings.anon_rate_limit_per_minute,
           "user": _env_int("AGORA_USER_RATE_LIMIT_PER_MINUTE", DEFAULT_USER_PER_MINUTE),
           "webhook": _env_int("AGORA_WEBHOOK_RATE_LIMIT_PER_MINUTE", DEFAULT_WEBHOOK_PER_MINUTE),
           "webhook_fail": settings.anon_rate_limit_per_minute}
    client = redis_client if redis_client is not None else _redis_client(settings)
    built: dict[str, Any] = {}
    for scope, n in per.items():
        local = AnonRateLimiter(n)
        built[scope] = RedisRateLimiter(client, scope, n, local) if client is not None else local
    return RateLimits(**built)


def has_plausible_credential(authorization: str | None) -> bool:
    """True for "Bearer dev:..." or a bearer token that passes the JWT structure check. Anything else counts as
    anonymous for the rate limit (whether it is VALID is decided later by the auth dependency)."""
    if not authorization or not authorization.lower().startswith("bearer "):
        return False
    token = authorization.split(" ", 1)[1].strip()
    if token.startswith("dev:"):
        return True
    from .auth import MalformedToken, precheck_jwt

    try:
        precheck_jwt(token)
    except MalformedToken:
        return False
    return True


def check_user_rate(request: Any, user_id: str) -> bool:
    """Per-member limit, called by the auth dependency after the token is verified. True = allowed."""
    limits = getattr(getattr(getattr(request, "app", None), "state", None), "rate_limits", None)
    return limits is None or limits.user.allow(f"u:{user_id}")
