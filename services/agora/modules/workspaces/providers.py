"""VPS provider interface, the in-memory fake (default) and the manual (FlokiNET-style) provider.

Nothing here provisions a real server. `VultrProvider` (vultr.py) is the only network client and is
used only when explicitly configured with an API key; tests and dev never use it.
"""
from __future__ import annotations

import itertools
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import ClassVar

from sqlalchemy.orm import Session


@dataclass
class Region:
    id: str
    city: str
    country: str  # ISO 3166-1 alpha-2
    continent: str = ""


@dataclass
class Plan:
    id: str
    vcpus: int
    ram_mb: int
    disk_gb: int
    monthly_price_minor: int  # USD cents
    currency: str = "USD"
    regions: list[str] = field(default_factory=list)


@dataclass
class InstanceStatus:
    instance_id: str
    status: str  # pending | running | stopped | destroyed
    main_ip: str | None = None


@dataclass
class Snapshot:
    id: str
    instance_id: str | None
    description: str
    status: str = "complete"  # pending | complete


class ProviderError(RuntimeError):
    pass


class VpsProvider(ABC):
    name: str = "abstract"
    automatic: bool = True  # False: a human operator does the work (manual provider)

    @abstractmethod
    def list_regions(self) -> list[Region]: ...

    @abstractmethod
    def list_plans(self) -> list[Plan]: ...

    @abstractmethod
    def create_instance(self, region: str, plan: str, user_data: str, label: str) -> str:
        """Create a server from cloud-init `user_data`; return the provider's instance id."""

    @abstractmethod
    def find_by_label(self, label: str) -> str | None:
        """The id of a live instance created with exactly this `label`, or None. Labels are deterministic per
        workspace (`agora-ws-<workspace id>`), so a retry after a crash or a rolled-back transaction adopts the
        server it already rented instead of renting a second one. Raises ProviderError if the lookup fails (the
        caller must then NOT create)."""

    @abstractmethod
    def get_status(self, instance_id: str) -> InstanceStatus: ...

    @abstractmethod
    def snapshot(self, instance_id: str, description: str) -> str:
        """Take a snapshot; return the snapshot id."""

    @abstractmethod
    def halt(self, instance_id: str) -> None: ...

    @abstractmethod
    def resume(self, instance_id: str) -> None: ...

    @abstractmethod
    def destroy(self, instance_id: str) -> None: ...

    @abstractmethod
    def list_snapshots(self, instance_id: str | None = None) -> list[Snapshot]: ...

    @abstractmethod
    def delete_snapshot(self, snapshot_id: str) -> None: ...

    def plan(self, plan_id: str) -> Plan | None:
        return next((p for p in self.list_plans() if p.id == plan_id), None)

    def region(self, region_id: str) -> Region | None:
        return next((r for r in self.list_regions() if r.id == region_id), None)


_FAKE_REGIONS = [
    Region("ams", "Amsterdam", "NL", "Europe"), Region("fra", "Frankfurt", "DE", "Europe"),
    Region("sto", "Stockholm", "SE", "Europe"), Region("ewr", "New Jersey", "US", "North America"),
    Region("sgp", "Singapore", "SG", "Asia"), Region("jnb", "Johannesburg", "ZA", "Africa"),
    Region("sao", "Sao Paulo", "BR", "South America"), Region("syd", "Sydney", "AU", "Australia"),
]
_FAKE_PLANS = [
    Plan("small-1c-2g", 1, 2048, 55, 1200), Plan("medium-2c-4g", 2, 4096, 80, 2400),
    Plan("large-4c-8g", 4, 8192, 160, 4800),
]


class FakeVpsProvider(VpsProvider):
    """In-memory provider. Instances become `running` after `boot_after_polls` status checks."""

    name = "fake"

    def __init__(self, boot_after_polls: int = 1, fail_create: bool = False):
        self.instances: dict[str, dict] = {}
        self.snapshots: dict[str, Snapshot] = {}
        self.calls: list[tuple] = []
        self.boot_after_polls = boot_after_polls
        self.fail_create = fail_create
        self._ids = itertools.count(1)

    def list_regions(self) -> list[Region]:
        return list(_FAKE_REGIONS)

    def list_plans(self) -> list[Plan]:
        return [Plan(**{**p.__dict__, "regions": [r.id for r in _FAKE_REGIONS]}) for p in _FAKE_PLANS]

    def create_instance(self, region: str, plan: str, user_data: str, label: str) -> str:
        self.calls.append(("create", region, plan, label))
        if self.fail_create:
            raise ProviderError("fake create failure")
        iid = f"fake-i-{next(self._ids)}"
        self.instances[iid] = {"region": region, "plan": plan, "user_data": user_data, "label": label,
                               "status": "pending", "polls": 0, "ip": f"203.0.113.{len(self.instances) + 10}"}
        return iid

    def find_by_label(self, label: str) -> str | None:
        self.calls.append(("find_by_label", label))
        return next((iid for iid, inst in self.instances.items() if inst["label"] == label), None)

    def _get(self, instance_id: str) -> dict:
        inst = self.instances.get(instance_id)
        if inst is None:
            raise ProviderError(f"unknown instance {instance_id}")
        return inst

    def get_status(self, instance_id: str) -> InstanceStatus:
        inst = self.instances.get(instance_id)
        if inst is None:
            return InstanceStatus(instance_id, "destroyed")
        if inst["status"] == "pending":
            inst["polls"] += 1
            if inst["polls"] >= self.boot_after_polls:
                inst["status"] = "running"
        return InstanceStatus(instance_id, inst["status"], inst["ip"])

    def snapshot(self, instance_id: str, description: str) -> str:
        self._get(instance_id)
        self.calls.append(("snapshot", instance_id))
        sid = f"fake-s-{next(self._ids)}"
        self.snapshots[sid] = Snapshot(sid, instance_id, description)
        return sid

    def halt(self, instance_id: str) -> None:
        self.calls.append(("halt", instance_id))
        self._get(instance_id)["status"] = "stopped"

    def resume(self, instance_id: str) -> None:
        self.calls.append(("resume", instance_id))
        self._get(instance_id)["status"] = "running"

    def destroy(self, instance_id: str) -> None:
        self.calls.append(("destroy", instance_id))
        self.instances.pop(instance_id, None)

    def list_snapshots(self, instance_id: str | None = None) -> list[Snapshot]:
        return [s for s in self.snapshots.values() if instance_id is None or s.instance_id == instance_id]

    def delete_snapshot(self, snapshot_id: str) -> None:
        self.calls.append(("delete_snapshot", snapshot_id))
        self.snapshots.pop(snapshot_id, None)


class ManualProvider(VpsProvider):
    """FlokiNET-style hosting with no API: every action becomes a task for a human operator.

    Tasks are rows in `workspaces_operator_tasks`; staff complete them through the admin routes
    (filling in the instance id / IP). Status is read from the latest completed task.
    """

    name = "manual"
    automatic = False

    REGIONS: ClassVar[list[Region]] = [Region("is-rey", "Reykjavik", "IS", "Europe"), Region("ro-buh", "Bucharest", "RO", "Europe"),
               Region("nl-ams", "Amsterdam", "NL", "Europe"), Region("fi-hel", "Helsinki", "FI", "Europe")]
    # Rough FlokiNET-like price points (spec: "from about EUR 8/month"); placeholders until a deal exists.
    PLANS: ClassVar[list[Plan]] = [Plan("manual-small", 1, 2048, 40, 1000), Plan("manual-medium", 2, 4096, 80, 2000)]

    def __init__(self, db: Session, workspace_id: str | None = None):
        self.db = db
        self.workspace_id = workspace_id

    def _task(self, action: str, details: dict) -> str:
        from .models import OperatorTask

        task = OperatorTask(workspace_id=self.workspace_id or "", provider="manual", action=action, details=details)
        self.db.add(task)
        self.db.flush()
        return task.id

    def list_regions(self) -> list[Region]:
        return list(self.REGIONS)

    def list_plans(self) -> list[Plan]:
        return [Plan(**{**p.__dict__, "regions": [r.id for r in self.REGIONS]}) for p in self.PLANS]

    def create_instance(self, region: str, plan: str, user_data: str, label: str) -> str:
        # The operator pastes user_data into the provider's panel; it contains no secrets (see templates.py).
        task_id = self._task("create", {"region": region, "plan": plan, "label": label, "user_data": user_data})
        return f"manual:{task_id}"

    def find_by_label(self, label: str) -> str | None:
        from sqlalchemy import select

        from .models import OperatorTask

        rows = self.db.execute(select(OperatorTask).where(OperatorTask.workspace_id == (self.workspace_id or ""),
                                                          OperatorTask.action == "create")).scalars().all()
        return next((f"manual:{t.id}" for t in rows if (t.details or {}).get("label") == label), None)

    def get_status(self, instance_id: str) -> InstanceStatus:
        from .models import OperatorTask

        task_id = instance_id.removeprefix("manual:")
        task = self.db.get(OperatorTask, task_id)
        if task is None:
            return InstanceStatus(instance_id, "destroyed")
        if task.status != "done":
            return InstanceStatus(instance_id, "pending")
        return InstanceStatus(instance_id, task.result.get("status", "running"), task.result.get("main_ip"))

    def snapshot(self, instance_id: str, description: str) -> str:
        return f"manual:{self._task('snapshot', {'instance_id': instance_id, 'description': description})}"

    def halt(self, instance_id: str) -> None:
        self._task("halt", {"instance_id": instance_id})

    def resume(self, instance_id: str) -> None:
        self._task("resume", {"instance_id": instance_id})

    def destroy(self, instance_id: str) -> None:
        self._task("destroy", {"instance_id": instance_id})

    def list_snapshots(self, instance_id: str | None = None) -> list[Snapshot]:
        return []  # tracked in the workspace row; the operator holds the provider-side list

    def delete_snapshot(self, snapshot_id: str) -> None:
        self._task("delete_snapshot", {"snapshot_id": snapshot_id})


_fake_singleton: FakeVpsProvider | None = None
_override: VpsProvider | None = None


def set_provider(provider: VpsProvider | None) -> None:
    """Tests: force every automatic workspace to use this provider."""
    global _override
    _override = provider


def get_provider(name: str, db: Session, workspace_id: str | None = None) -> VpsProvider:
    global _fake_singleton
    if name == "manual":
        return ManualProvider(db, workspace_id)
    if _override is not None:
        return _override
    if name == "vultr":
        import os

        key = os.environ.get("AGORA_WORKSPACES_VULTR_API_KEY", "")
        if key and os.environ.get("AGORA_WORKSPACES_ENABLE_REAL_PROVIDER") == "1":
            from .vultr import VultrProvider

            return VultrProvider(key)
        raise ProviderError("Vultr is not enabled (needs API key and AGORA_WORKSPACES_ENABLE_REAL_PROVIDER=1)")
    if _fake_singleton is None:
        _fake_singleton = FakeVpsProvider()
    return _fake_singleton
