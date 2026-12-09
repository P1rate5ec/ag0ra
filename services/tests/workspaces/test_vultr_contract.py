"""Contract tests for VultrProvider (Vultr API v2). UNVERIFIED LIVE: no Vultr account may be used, so the responses
are hand-recorded fixtures (tests/workspaces/fixtures/vultr/) written from the documented v2 shapes, and the
requests are checked against the documented paths and bodies. A human must re-run these flows against a real
sandbox account before enabling the provider (docs/NEEDS_HUMAN.md)."""
from __future__ import annotations

import base64
import json
from pathlib import Path

import httpx
import pytest

from agora.modules.workspaces.providers import ProviderError
from agora.modules.workspaces.vultr import BASE_URL, VultrHTTPError, VultrProvider

FIX = Path(__file__).parent / "fixtures" / "vultr"
INSTANCE = "cb676a46-66fd-4dfb-b839-443f2e6c0b60"


def fx(name: str) -> dict:
    return json.loads((FIX / f"{name}.json").read_text())


class Recorder:
    """Mock Vultr: routes (method, path[, cursor]) to (status, fixture or None); records every request."""

    def __init__(self, routes: dict):
        self.routes, self.requests = routes, []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        assert req.url.host == "api.vultr.com" and req.url.path.startswith("/v2/")
        assert req.headers["authorization"] == "Bearer TEST-KEY"
        key = (req.method, req.url.path.removeprefix("/v2"), req.url.params.get("cursor", ""))
        status, body = self.routes.get(key) or self.routes.get(key[:2]) or (404, "error_404")
        if isinstance(body, str):
            return httpx.Response(status, json=fx(body))
        return httpx.Response(status, **({"json": body} if body is not None else {}))


def provider(routes: dict, **kw) -> tuple[VultrProvider, Recorder]:
    rec = Recorder(routes)
    return VultrProvider("TEST-KEY", transport=httpx.MockTransport(rec), sleep=lambda s: None, **kw), rec


def test_base_url_is_v2():
    assert BASE_URL == "https://api.vultr.com/v2"


def test_list_regions_follows_cursor_pagination():
    p, rec = provider({("GET", "/regions", ""): (200, "regions_page1"),
                       ("GET", "/regions", "bmV4dF9fZXdy"): (200, "regions_page2")})
    regions = p.list_regions()
    assert [(r.id, r.city, r.country, r.continent) for r in regions] == [
        ("ams", "Amsterdam", "NL", "Europe"), ("fra", "Frankfurt", "DE", "Europe"), ("yto", "Toronto", "CA", "North America")]
    assert [r.url.params.get("per_page") for r in rec.requests] == ["500", "500"]
    assert "cursor" not in rec.requests[0].url.params and rec.requests[1].url.params["cursor"] == "bmV4dF9fZXdy"


def test_list_plans_converts_dollars_to_cents():
    p, _ = provider({("GET", "/plans"): (200, "plans")})
    plans = {pl.id: pl for pl in p.list_plans()}
    assert plans["vc2-1c-1gb"].monthly_price_minor == 500 and plans["vc2-2c-4gb"].monthly_price_minor == 2000
    assert plans["vhf-1c-1gb"].monthly_price_minor == 667  # float dollars rounded, not truncated
    assert (plans["vc2-2c-4gb"].vcpus, plans["vc2-2c-4gb"].ram_mb, plans["vc2-2c-4gb"].disk_gb) == (2, 4096, 80)
    assert plans["vc2-1c-1gb"].regions == ["ams", "fra", "yto"] and plans["vc2-1c-1gb"].currency == "USD"


def test_create_instance_request_body_and_parsing():
    p, rec = provider({("POST", "/instances"): (202, "instance_create_202")})
    user_data = "#cloud-config\npackages: [curl]\n"
    iid = p.create_instance("ams", "vc2-1c-1gb", user_data, "agora-ws-" + "x" * 80)
    assert iid == INSTANCE
    body = json.loads(rec.requests[0].content)
    assert set(body) == {"region", "plan", "os_id", "label", "user_data", "tags", "backups", "enable_ipv6"}
    assert body["region"] == "ams" and body["plan"] == "vc2-1c-1gb" and body["os_id"] == 2284
    assert base64.b64decode(body["user_data"]).decode() == user_data  # documented: base64-encoded user-data
    assert len(body["label"]) == 60 and body["tags"] == ["agora-workspace"]
    assert body["backups"] == "disabled" and body["enable_ipv6"] is True
    assert rec.requests[0].headers["content-type"] == "application/json"
    # the documented create response carries the root password; the provider returns only the id and keeps nothing
    assert "default_password" not in json.dumps(vars(p), default=str)


def test_create_instance_os_id_is_configurable():
    p, rec = provider({("POST", "/instances"): (202, "instance_create_202")}, os_id=1743)
    p.create_instance("ams", "vc2-1c-1gb", "#cloud-config\n", "l")
    assert json.loads(rec.requests[0].content)["os_id"] == 1743


@pytest.mark.parametrize("fixture,status,ip", [
    ("instance_create_202", "pending", "0.0.0.0"),   # status pending, server_status none
    ("instance_installing", "pending", "203.0.113.10"),  # active but still installing
    ("instance_running", "running", "203.0.113.10"),
    ("instance_stopped", "stopped", "203.0.113.10"),
])
def test_get_status_maps_documented_states(fixture, status, ip):
    p, rec = provider({("GET", f"/instances/{INSTANCE}"): (200, fixture)})
    st = p.get_status(INSTANCE)
    assert (st.instance_id, st.status, st.main_ip) == (INSTANCE, status, ip)
    assert rec.requests[0].url.path == f"/v2/instances/{INSTANCE}"


def test_get_status_404_is_destroyed_but_other_errors_raise():
    p, _ = provider({})
    assert p.get_status(INSTANCE).status == "destroyed"
    # an instance id that merely contains "404" must not turn a server error into "destroyed"
    p, _ = provider({("GET", "/instances/aa404bb"): (500, {"error": "boom", "status": 500})})
    with pytest.raises(VultrHTTPError) as e:
        p.get_status("aa404bb")
    assert e.value.status == 500


def test_power_and_destroy_paths():
    routes = {("POST", f"/instances/{INSTANCE}/halt"): (204, None), ("POST", f"/instances/{INSTANCE}/start"): (204, None),
              ("DELETE", f"/instances/{INSTANCE}"): (204, None)}
    p, rec = provider(routes)
    p.halt(INSTANCE)
    p.resume(INSTANCE)
    p.destroy(INSTANCE)
    assert [(r.method, r.url.path) for r in rec.requests] == [
        ("POST", f"/v2/instances/{INSTANCE}/halt"), ("POST", f"/v2/instances/{INSTANCE}/start"),
        ("DELETE", f"/v2/instances/{INSTANCE}")]
    assert all(not r.content for r in rec.requests)


def test_snapshots_create_list_filter_delete():
    sid = "0b4a4ef1-1c3e-4a1b-9b3d-0e9b3f4c2a11"
    p, rec = provider({("POST", "/snapshots"): (201, "snapshot_create_201"), ("GET", "/snapshots"): (200, "snapshots"),
                       ("DELETE", f"/snapshots/{sid}"): (204, None)})
    assert p.snapshot(INSTANCE, f"agora ws {INSTANCE} grace " + "y" * 300) == sid
    body = json.loads(rec.requests[0].content)
    assert body["instance_id"] == INSTANCE and len(body["description"]) == 200
    mine = p.list_snapshots(INSTANCE)
    assert [s.id for s in mine] == [sid] and mine[0].status == "complete"
    assert len(p.list_snapshots()) == 2
    p.delete_snapshot(sid)
    assert rec.requests[-1].method == "DELETE" and rec.requests[-1].url.path == f"/v2/snapshots/{sid}"


@pytest.mark.parametrize("status,fixture", [(400, "error_400"), (401, "error_401"), (404, "error_404")])
def test_errors_raise_provider_error_without_secrets(status, fixture):
    p, _ = provider({("POST", "/instances"): (status, fixture)})
    with pytest.raises(ProviderError) as e:
        p.create_instance("ams", "nope", "#cloud-config\n", "l")
    msg = str(e.value)
    assert f"-> {status}" in msg and "TEST-KEY" not in msg and fx(fixture)["error"] not in msg
    assert e.value.status == status


def test_rate_limit_is_retried_then_gives_up():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(429, headers={"retry-after": "1"}, json={"error": "Rate limit exceeded", "status": 429})
        return httpx.Response(200, json=fx("plans"))

    waits: list[float] = []
    p = VultrProvider("TEST-KEY", transport=httpx.MockTransport(handler), sleep=waits.append)
    assert len(p.list_plans()) == 3 and calls["n"] == 3 and waits == [1.0, 1.0]

    p = VultrProvider("TEST-KEY", transport=httpx.MockTransport(lambda r: httpx.Response(429)), sleep=lambda s: None)
    with pytest.raises(VultrHTTPError) as e:
        p.create_instance("ams", "vc2-1c-1gb", "#cloud-config\n", "l")
    assert e.value.status == 429


def test_post_is_not_retried_on_server_error():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        return httpx.Response(503)

    p = VultrProvider("TEST-KEY", transport=httpx.MockTransport(handler), sleep=lambda s: None)
    with pytest.raises(VultrHTTPError):
        p.create_instance("ams", "vc2-1c-1gb", "#cloud-config\n", "l")
    assert calls["n"] == 1  # a 5xx on create may have created a server: never blindly repeat it


def test_network_failure_is_provider_error():
    def boom(req):
        raise httpx.ConnectError("down")

    p = VultrProvider("TEST-KEY", transport=httpx.MockTransport(boom), sleep=lambda s: None)
    with pytest.raises(ProviderError):
        p.list_regions()


def test_find_by_label_lists_instances_filtered_by_label():
    body = {"instances": [{"id": "other", "label": "agora-ws-x-longer"}, {"id": INSTANCE, "label": "agora-ws-x"}],
            "meta": {"total": 2, "links": {"next": "", "prev": ""}}}
    p, rec = provider({("GET", "/instances"): (200, body)})
    assert p.find_by_label("agora-ws-x") == INSTANCE  # exact match only, even if the API matched a prefix
    assert rec.requests[0].url.params["label"] == "agora-ws-x"
    p, _ = provider({("GET", "/instances"): (200, {"instances": [], "meta": {"links": {"next": ""}}})})
    assert p.find_by_label("agora-ws-y") is None
    p, _ = provider({("GET", "/instances"): (401, "error_401")})
    with pytest.raises(ProviderError):
        p.find_by_label("agora-ws-y")  # a failed lookup raises: the caller must not create blind
