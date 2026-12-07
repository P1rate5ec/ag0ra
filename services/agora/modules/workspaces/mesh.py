"""Private mesh networking for workspaces (Tailscale-style, self-hostable with Headscale).

`MeshProvider` is the interface; `FakeMeshProvider` is the default and what tests use; `HeadscaleProvider` (headscale.py) talks to a
self-hosted Headscale control server over its REST API (verified live against Headscale v0.29.7, see that file);
`TailscaleProvider` is a stub for groups that run their own tailnet (they paste an auth key on their side; Agora
never receives or stores it).

Isolation model (one Headscale, many groups): a Headscale user `g-<group>` per group owns that group's nodes. Member
devices are tagged `tag:g-<group>`, the group's server is tagged `tag:s-<group>`. The generated ACL only allows
traffic inside one group's two tags, so groups cannot reach each other. The policy shape (classic `acls`, `name@`
owners) was accepted by a live Headscale v0.29.7 on 2026-12-06; nodes registered with tagged keys are owned by
Headscale's built-in `tagged-devices` user, so nodes are matched to a group by tag.
"""
from __future__ import annotations

import itertools
import json
import os
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta


class MeshError(RuntimeError):
    pass


@dataclass
class MeshNode:
    id: str
    name: str
    user: str
    tags: list[str] = field(default_factory=list)
    key_id: str | None = None  # pre-auth key the node registered with (Headscale: node.preAuthKey.id)
    expired: bool = False
    ip: str | None = None


@dataclass
class PreAuthKey:
    id: str
    key: str  # the secret: shown once to the person who asked, never stored by Agora
    expires_at: datetime
    tags: list[str]


def group_slug(group_id: str) -> str:
    """Safe short slug for Headscale user and tag names (lowercase letters, digits and hyphens only)."""
    s = re.sub(r"[^a-z0-9]", "", group_id.lower())[:16]
    if not s:
        raise MeshError("bad group id")
    return s


def user_name(group_id: str) -> str:
    return f"g-{group_slug(group_id)}"


def device_tag(group_id: str) -> str:
    return f"tag:g-{group_slug(group_id)}"


def server_tag(group_id: str) -> str:
    return f"tag:s-{group_slug(group_id)}"


# ---- ACL generation ------------------------------------------------------------------------------------

def build_acl(group_ids: list[str], server_ports: dict[str, list[int]] | None = None) -> dict:
    """The whole tailnet policy for the given groups.

    Per group: members' devices and the group's server may talk to each other (all ports for devices among
    themselves; only the workspace ports towards the server). Nothing else is allowed, so two groups never reach each
    other (default deny). `tagOwners` lets only the group's own Headscale user mint keys with that group's tags.
    UNVERIFIED: classic `acls` (rather than the newer `grants`) and the `name@` user form on Headscale 0.29.
    """
    server_ports = server_ports or {}
    tag_owners: dict[str, list[str]] = {}
    acls: list[dict] = []
    for gid in sorted(set(group_ids)):
        dev, srv, owner = device_tag(gid), server_tag(gid), f"{user_name(gid)}@"
        tag_owners[dev] = [owner]
        tag_owners[srv] = [owner]
        ports = server_ports.get(gid) or [22, 80, 443]
        port_list = ",".join(str(p) for p in sorted(set(ports)))
        acls.append({"action": "accept", "src": [dev, srv], "dst": [f"{dev}:*"]})
        acls.append({"action": "accept", "src": [dev, srv], "dst": [f"{srv}:{port_list}"]})
        acls.append({"action": "accept", "src": [srv], "dst": [f"{dev}:*"]})
    return {"tagOwners": tag_owners, "acls": acls}


def acl_allows(policy: dict, src_tag: str, dst_tag: str, port: int) -> bool:
    """Tiny evaluator for the policies `build_acl` writes (used by tests to prove isolation)."""
    for rule in policy.get("acls", []):
        if rule.get("action") != "accept" or src_tag not in rule.get("src", []):
            continue
        for dst in rule.get("dst", []):
            tag, _, ports = dst.rpartition(":")
            if tag != dst_tag:
                continue
            if ports == "*" or port in {int(p) for p in ports.split(",")}:
                return True
    return False


# ---- providers -----------------------------------------------------------------------------------------

class MeshProvider(ABC):
    name = "abstract"

    @abstractmethod
    def ensure_group(self, group_id: str) -> str:
        """Create the group's user/namespace if missing; return its name."""

    @abstractmethod
    def create_key(self, group_id: str, kind: str, ttl: timedelta) -> PreAuthKey:
        """Single-use pre-auth key. kind: 'device' | 'server'."""

    @abstractmethod
    def expire_key(self, group_id: str, key: str) -> None: ...

    @abstractmethod
    def list_nodes(self, group_id: str) -> list[MeshNode]: ...

    @abstractmethod
    def expire_node(self, node_id: str) -> None: ...

    @abstractmethod
    def delete_node(self, node_id: str) -> None: ...

    @abstractmethod
    def set_policy(self, policy: dict) -> None: ...


class FakeMeshProvider(MeshProvider):
    name = "fake"

    def __init__(self) -> None:
        self.users: set[str] = set()
        self.keys: dict[str, dict] = {}
        self.nodes: dict[str, MeshNode] = {}
        self.policy: dict = {}
        self.calls: list[tuple] = []
        self._ids = itertools.count(1)

    def ensure_group(self, group_id: str) -> str:
        self.users.add(user_name(group_id))
        return user_name(group_id)

    def create_key(self, group_id: str, kind: str, ttl: timedelta) -> PreAuthKey:
        if user_name(group_id) not in self.users:
            raise MeshError("group has no mesh user")
        kid = str(next(self._ids))
        tag = server_tag(group_id) if kind == "server" else device_tag(group_id)
        k = PreAuthKey(kid, f"fake-secret-{kid}", datetime.now(UTC) + ttl, [tag])
        self.keys[kid] = {"group": group_id, "expired": False, "used": False, "tags": [tag]}
        self.calls.append(("create_key", group_id, kind))
        return k

    def expire_key(self, group_id: str, key: str) -> None:
        kid = key.removeprefix("id:")
        if kid in self.keys:
            self.keys[kid]["expired"] = True
        self.calls.append(("expire_key", kid))

    def join(self, key_id: str, name: str) -> MeshNode:
        """Test helper: a machine joins with a key (single use)."""
        info = self.keys[key_id]
        if info["expired"] or info["used"]:
            raise MeshError("key expired or used")
        info["used"] = True
        n = MeshNode(str(next(self._ids)), name, user_name(info["group"]), list(info["tags"]), key_id)
        self.nodes[n.id] = n
        return n

    def list_nodes(self, group_id: str) -> list[MeshNode]:
        return [n for n in self.nodes.values() if n.user == user_name(group_id)]

    def expire_node(self, node_id: str) -> None:
        self.calls.append(("expire_node", node_id))
        if node_id in self.nodes:
            self.nodes[node_id].expired = True

    def delete_node(self, node_id: str) -> None:
        self.calls.append(("delete_node", node_id))
        self.nodes.pop(node_id, None)

    def set_policy(self, policy: dict) -> None:
        self.policy = json.loads(json.dumps(policy))


class TailscaleProvider(MeshProvider):
    """Stub for groups that prefer their own tailnet. The group creates auth keys in its own Tailscale admin
    console and pastes one into the install command on its own machine. Agora never sees or stores that key and
    cannot list, expire or police the group's nodes, so every method says so."""

    name = "tailscale"

    def _no(self, *_a, **_k):
        raise MeshError("this group runs its own tailnet: manage keys and devices in your Tailscale admin console")

    ensure_group = create_key = expire_key = list_nodes = expire_node = delete_node = set_policy = _no  # type: ignore[assignment]


_override: MeshProvider | None = None
_fake: FakeMeshProvider | None = None


def set_mesh_provider(p: MeshProvider | None) -> None:
    global _override
    _override = p


def get_mesh_provider(name: str = "") -> MeshProvider:
    global _fake
    if _override is not None:
        return _override
    name = name or os.environ.get("AGORA_MESH_PROVIDER", "fake")
    if name == "headscale":
        url, key = os.environ.get("AGORA_HEADSCALE_URL", ""), os.environ.get("AGORA_HEADSCALE_API_KEY", "")
        if url and key and os.environ.get("AGORA_WORKSPACES_ENABLE_REAL_PROVIDER") == "1":
            from .headscale import HeadscaleProvider

            return HeadscaleProvider(url, key)
        raise MeshError("Headscale is not enabled (needs URL, API key and AGORA_WORKSPACES_ENABLE_REAL_PROVIDER=1)")
    if name == "tailscale":
        return TailscaleProvider()
    if _fake is None:
        _fake = FakeMeshProvider()
    return _fake


def __getattr__(name: str):  # `mesh.HeadscaleProvider` stays importable without a circular import
    if name == "HeadscaleProvider":
        from .headscale import HeadscaleProvider

        return HeadscaleProvider
    raise AttributeError(name)
