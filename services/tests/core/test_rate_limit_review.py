"""Review findings 4 (a slow Redis must not block the event loop; circuit breaker) and 5 (signed webhooks are not
anonymous traffic: own limit, rejected calls still capped at the anonymous rate)."""
from __future__ import annotations

import asyncio
import time

import httpx
from fastapi.testclient import TestClient

from agora.core import http as core_http
from agora.core.config import get_settings
from agora.core.http import AnonRateLimiter, RedisRateLimiter


class _SlowRedis:
    def __init__(self, delay: float) -> None:
        self.delay, self.calls = delay, 0

    def pipeline(self):
        outer = self

        class P:
            def incr(self, k):
                pass

            def expire(self, k, s):
                pass

            def execute(self):
                outer.calls += 1
                time.sleep(outer.delay)  # a blocking socket call, as redis-py makes
                return [1, True]
        return P()

    def get(self, k):
        self.calls += 1
        time.sleep(self.delay)


def test_circuit_breaker_stops_calling_a_slow_redis():
    r = _SlowRedis(0.15)
    lim = RedisRateLimiter(r, "ip", 100, AnonRateLimiter(100))
    assert lim.allow("x")
    assert lim.circuit_open() and lim.trips == 1
    for _ in range(20):
        assert lim.allow("x")
    assert r.calls == 1  # the in-process fallback answered while the circuit was open


def _app(monkeypatch, redis_client=None, **env: str):
    from agora.main import create_app

    for k, v in env.items():
        monkeypatch.setenv(k, v)
    get_settings.cache_clear()
    if redis_client is not None:
        real = core_http.build_rate_limits
        monkeypatch.setattr(core_http, "build_rate_limits", lambda s, redis_client=redis_client: real(s, redis_client))
    return create_app()


def test_slow_redis_does_not_block_the_event_loop(monkeypatch):
    app = _app(monkeypatch, _SlowRedis(0.4))
    ticks = 0

    async def ticker(stop: asyncio.Event) -> None:
        nonlocal ticks
        while not stop.is_set():
            await asyncio.sleep(0.01)
            ticks += 1

    async def main() -> int:
        stop = asyncio.Event()
        t = asyncio.create_task(ticker(stop))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            r = await c.get("/healthz")
        stop.set()
        await t
        return r.status_code

    try:
        assert asyncio.run(main()) == 200
    finally:
        get_settings.cache_clear()
    assert ticks >= 15  # ~0.4 s of Redis wait: the loop kept running (blocked, it would tick ~once)


def _hook(c: TestClient, token: str) -> int:
    return c.post("/v1/bridge/zulip/events", json={"token": token, "message": {}}).status_code


def test_signed_webhooks_are_not_counted_as_anonymous(monkeypatch):
    app = _app(monkeypatch, AGORA_ANON_RATE_LIMIT_PER_MINUTE="3", AGORA_IP_RATE_LIMIT_PER_MINUTE="3",
               AGORA_ZULIP_WEBHOOK_TOKEN="engine-token")
    try:
        with TestClient(app) as c:
            codes = [_hook(c, "engine-token") for _ in range(8)]
    finally:
        get_settings.cache_clear()
    assert codes == [200] * 8  # before: 429 from the 4th call (one engine IP = one anonymous client)


def test_rejected_webhook_calls_are_capped_at_the_anonymous_rate(monkeypatch):
    app = _app(monkeypatch, AGORA_ANON_RATE_LIMIT_PER_MINUTE="3", AGORA_ZULIP_WEBHOOK_TOKEN="engine-token")
    try:
        with TestClient(app) as c:
            bad = [_hook(c, "guess") for _ in range(5)]
            after = _hook(c, "engine-token")
    finally:
        get_settings.cache_clear()
    assert bad == [401, 401, 401, 429, 429] and after == 429  # this IP is flooding: blocked for the minute


def test_webhooks_have_their_own_limit(monkeypatch):
    app = _app(monkeypatch, AGORA_WEBHOOK_RATE_LIMIT_PER_MINUTE="2", AGORA_ZULIP_WEBHOOK_TOKEN="engine-token")
    try:
        with TestClient(app) as c:
            codes = [_hook(c, "engine-token") for _ in range(3)]
    finally:
        get_settings.cache_clear()
    assert codes == [200, 200, 429]
