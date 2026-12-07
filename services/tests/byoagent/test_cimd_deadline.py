"""CIMD fetch cannot pin server resources: a wall-clock deadline over the whole exchange (a host that stalls before the
response headers is abandoned), a cap on concurrent fetches (fail fast, no queueing), the request's DB connection is
released before the fetch, and deprecated IPv6 site-local addresses are refused. Fake transports only, no network."""
from __future__ import annotations

import threading
import time
from datetime import timedelta

import httpx
import pytest

from agora.core.db import utcnow
from agora.modules.byoagent import cimd, oauth
from agora.modules.byoagent.models import OAuthClient

URL = "https://app.example/oauth/client.json"
DOC = {"client_id": URL, "redirect_uris": ["https://app.example/cb"], "token_endpoint_auth_method": "none"}


@pytest.fixture
def stall(monkeypatch):
    """A transport that blocks (as a slow-trickle host would during connect/TLS/headers) until released."""
    monkeypatch.delenv("AGORA_EGRESS_PROXY", raising=False)
    monkeypatch.setattr(cimd, "DEADLINE_S", 0.3)
    release = threading.Event()
    calls: list[float] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(time.monotonic())
        release.wait(10)
        return httpx.Response(200, json=DOC)

    cimd.set_resolver(lambda host, port: ["93.184.216.34"])
    cimd.set_transport(httpx.MockTransport(handler))
    yield {"release": release, "calls": calls}
    release.set()
    cimd.set_resolver(None)
    cimd.set_transport(None)


def test_deadline_covers_the_header_phase(stall):
    t0 = time.monotonic()
    assert cimd.fetch(URL) is None
    assert time.monotonic() - t0 < 2.0  # returned at the 0.3 s deadline, not after the stalled host answered
    assert len(stall["calls"]) == 1


def test_concurrent_fetches_are_capped_and_fail_fast(stall, monkeypatch):
    monkeypatch.setattr(cimd, "_slots", threading.BoundedSemaphore(1))
    assert cimd.fetch(URL) is None  # times out, but its worker is still stuck in the stalled host: slot still held
    t0 = time.monotonic()
    with pytest.raises(cimd.Busy):
        cimd.fetch(URL)
    assert time.monotonic() - t0 < 0.2  # non-blocking: no waiting for a slot
    stall["release"].set()  # the stuck worker finishes and gives its slot back
    for _ in range(50):
        if cimd._slots.acquire(blocking=False):
            cimd._slots.release()
            break
        time.sleep(0.02)
    assert cimd.fetch(URL) == DOC


def test_busy_maps_to_an_oauth_error(monkeypatch, db):
    def busy(url: str) -> dict:
        raise cimd.Busy("full")

    monkeypatch.setattr(cimd, "_bounded_fetch", busy)
    with pytest.raises(oauth.OAuthError) as e:
        oauth.start_authorization(db, {"client_id": URL})
    assert e.value.error == "temporarily_unavailable"


def test_db_connection_released_before_fetch(db):
    db.add(OAuthClient(client_id=URL, kind="cimd", client_name="old", redirect_uris=["https://app.example/old"],
                       fetched_at=utcnow() - timedelta(days=2)))
    db.commit()
    seen: list[bool] = []

    def fetcher(url: str) -> dict:
        seen.append(db.in_transaction())
        return DOC

    cimd.set_fetcher(fetcher)
    try:
        row = oauth.resolve_client(db, URL)
    finally:
        cimd.set_fetcher(None)
    assert seen == [False]  # the stale-row SELECT's connection went back to the pool before the remote fetch
    assert row is not None and row.redirect_uris == ["https://app.example/cb"]
    assert db.query(OAuthClient).filter_by(client_id=URL).count() == 1  # updated in place, not duplicated


def test_pending_writes_are_not_rolled_back(db):
    db.add(OAuthClient(client_id="cli_pending", kind="dcr", redirect_uris=["https://x.example/cb"]))
    cimd.set_fetcher(lambda url: DOC)
    try:
        assert oauth.resolve_client(db, URL) is not None
    finally:
        cimd.set_fetcher(None)
    assert db.query(OAuthClient).filter_by(client_id="cli_pending").count() == 1


@pytest.mark.parametrize("addr", ["fec0::1", "feff:ffff::1", "fec0:0:0:1::5"])
def test_site_local_ipv6_refused(addr):
    assert not cimd.ip_allowed(addr)
