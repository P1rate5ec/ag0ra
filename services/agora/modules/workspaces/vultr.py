"""Vultr API v2 client. NEVER used in tests or dev; enabled only with a real key AND an explicit flag.

Paths and JSON field names were cross-checked on 2026-12-05 against Vultr's official Go client
(github.com/vultr/govultr, master: instance.go, snapshot.go, plan.go, meta.go) and are marked "checked (govultr)".
Nothing here has been run against the live API; a human must test it with a sandbox account before use.
Contract tests (tests/workspaces/test_vultr_contract.py, fixtures in tests/workspaces/fixtures/vultr/) pin the request
paths, bodies, response parsing and error handling to the documented API v2 shapes; they are UNVERIFIED LIVE.
Response-shape details not visible in govultr stay marked UNVERIFIED. Prices from Vultr are in USD dollars (float `monthly_cost`); we convert to cents.
"""
from __future__ import annotations

import base64
import time
from collections.abc import Callable

import httpx

from .providers import InstanceStatus, Plan, ProviderError, Region, Snapshot, VpsProvider

BASE_URL = "https://api.vultr.com/v2"
# UNVERIFIED: Ubuntu 24.04 LTS x64 os_id; look it up with GET /os before first use.
DEFAULT_OS_ID = 2284


class VultrHTTPError(ProviderError):
    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


class VultrProvider(VpsProvider):
    name = "vultr"
    MAX_ATTEMPTS = 3  # 429 (rate limited: Vultr documents a per-key request rate limit) is retried for any method

    def __init__(self, api_key: str, transport: httpx.BaseTransport | None = None, os_id: int = DEFAULT_OS_ID,
                 sleep: Callable[[float], None] = time.sleep):
        self.os_id = os_id
        self._sleep = sleep
        self.client = httpx.Client(base_url=BASE_URL, transport=transport, timeout=30.0,
                                   headers={"Authorization": f"Bearer {api_key}"})

    def _req(self, method: str, path: str, **kwargs) -> dict:
        for attempt in range(1, self.MAX_ATTEMPTS + 1):
            try:
                resp = self.client.request(method, path, **kwargs)
            except httpx.HTTPError as exc:
                raise VultrHTTPError(f"vultr {method} {path} unreachable: {type(exc).__name__}", 0) from None
            retry = resp.status_code == 429 or (method == "GET" and resp.status_code >= 500)
            if retry and attempt < self.MAX_ATTEMPTS:
                try:
                    wait = min(float(resp.headers.get("retry-after", "")), 10.0)
                except ValueError:
                    wait = 0.5 * 2 ** (attempt - 1)
                self._sleep(wait)
                continue
            if resp.status_code >= 400:
                # Never include the request headers (API key) or the body (may echo input) in the error.
                raise VultrHTTPError(f"vultr {method} {path} -> {resp.status_code}", resp.status_code)
            try:
                return resp.json() if resp.content else {}
            except ValueError:
                raise VultrHTTPError(f"vultr {method} {path} answered non-JSON", resp.status_code) from None
        raise AssertionError("unreachable")

    def _paged(self, path: str, key: str, extra: dict | None = None) -> list[dict]:
        out: list[dict] = []
        cursor = ""
        for _ in range(50):
            params = {"per_page": 500, **(extra or {}), **({"cursor": cursor} if cursor else {})}
            data = self._req("GET", path, params=params)
            out.extend(data.get(key, []))
            cursor = data.get("meta", {}).get("links", {}).get("next", "")  # checked (govultr meta.go): meta.links.next cursor
            if not cursor:
                break
        return out

    def list_regions(self) -> list[Region]:
        # UNVERIFIED (not checked): GET /regions -> {"regions": [{"id","city","country","continent"}]}
        return [Region(r["id"], r.get("city", ""), r.get("country", ""), r.get("continent", ""))
                for r in self._paged("/regions", "regions")]

    def list_plans(self) -> list[Plan]:
        # checked (govultr plan.go): GET /plans -> {"plans": [{"id","vcpu_count","ram","disk","monthly_cost","locations"}]}
        return [Plan(p["id"], p.get("vcpu_count", 0), p.get("ram", 0), p.get("disk", 0),
                     round(float(p.get("monthly_cost", 0)) * 100), "USD", list(p.get("locations", [])))
                for p in self._paged("/plans", "plans")]

    def create_instance(self, region: str, plan: str, user_data: str, label: str) -> str:
        # checked (govultr): POST /instances {region, plan, os_id, user_data, label, tags, backups, enable_ipv6}
        # -> {"instance": {...}}. user_data is base64 (govultr docs say userdata is base64-encoded).
        body = {"region": region, "plan": plan, "os_id": self.os_id, "label": label[:60],
                "user_data": base64.b64encode(user_data.encode()).decode(), "tags": ["agora-workspace"],
                "backups": "disabled", "enable_ipv6": True}
        return self._req("POST", "/instances", json=body)["instance"]["id"]

    def find_by_label(self, label: str) -> str | None:
        # checked (govultr instance.go ListOptions): GET /instances?label=<label> -> {"instances": [...], "meta"}.
        # The filter is re-checked here on the exact label (UNVERIFIED live: whether Vultr matches exactly or by prefix).
        for inst in self._paged("/instances", "instances", {"label": label[:60]}):
            if inst.get("label") == label[:60] and inst.get("id"):
                return str(inst["id"])
        return None

    def get_status(self, instance_id: str) -> InstanceStatus:
        # checked (govultr): GET /instances/{id} -> {"instance": {"status","power_status","server_status","main_ip"}}
        try:
            inst = self._req("GET", f"/instances/{instance_id}")["instance"]
        except VultrHTTPError as exc:
            if exc.status == 404:
                return InstanceStatus(instance_id, "destroyed")
            raise
        if inst.get("status") != "active" or inst.get("server_status") not in ("ok", None):
            status = "pending"
        else:
            status = "running" if inst.get("power_status") == "running" else "stopped"
        return InstanceStatus(instance_id, status, inst.get("main_ip"))

    def snapshot(self, instance_id: str, description: str) -> str:
        # checked (govultr snapshot.go): POST /snapshots {instance_id, description} -> {"snapshot": {...}}
        data = self._req("POST", "/snapshots", json={"instance_id": instance_id, "description": description[:200]})
        return data["snapshot"]["id"]

    def halt(self, instance_id: str) -> None:
        # checked (govultr): POST /instances/{id}/halt. Believed (UNVERIFIED): Vultr still bills halted instances.
        self._req("POST", f"/instances/{instance_id}/halt")

    def resume(self, instance_id: str) -> None:
        # checked (govultr): POST /instances/{id}/start
        self._req("POST", f"/instances/{instance_id}/start")

    def destroy(self, instance_id: str) -> None:
        # checked (govultr): DELETE /instances/{id}
        self._req("DELETE", f"/instances/{instance_id}")

    def list_snapshots(self, instance_id: str | None = None) -> list[Snapshot]:
        # checked (govultr): GET /snapshots -> {"snapshots": [{"id","description","status",...}]} (no instance id;
        # we encode the instance id in the description when we create them).
        snaps = [Snapshot(s["id"], None, s.get("description", ""), s.get("status", ""))
                 for s in self._paged("/snapshots", "snapshots")]
        if instance_id:
            snaps = [s for s in snaps if instance_id in s.description]
        return snaps

    def delete_snapshot(self, snapshot_id: str) -> None:
        # checked (govultr): DELETE /snapshots/{id}
        self._req("DELETE", f"/snapshots/{snapshot_id}")
