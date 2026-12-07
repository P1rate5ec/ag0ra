"""Client for a self-hosted Headscale control server (REST API v1, Bearer API key).

Verified live on 2026-12-06 against Headscale v0.29.7 (Docker Hub `headscale/headscale:0.29.7`) with a real Tailscale
client (v1.104.7) registering through a key minted by this class: see `tests/workspaces/test_live_headscale.py` and
`scripts/live_workspaces.sh`. Facts this code relies on, all observed on that version:

- Users: `GET /api/v1/user?name=` -> `{"users": [...]}` (empty list when missing), `POST /api/v1/user {"name"}`.
  Users have numeric ids (string-encoded uint64); pre-auth keys take the **id**, not the name.
- Pre-auth keys: `POST /api/v1/preauthkey {"user": "<id>", "reusable", "ephemeral", "expiration", "aclTags"}` ->
  `{"preAuthKey": {"id", "key", ...}}`; `POST /api/v1/preauthkey/expire {"id": "<key id>"}`.
- Nodes registered with a tagged key belong to the built-in user `tagged-devices`, not to the user that owned the key
  (`GET /api/v1/node?user=g-...` returns nothing for them). So `list_nodes` lists all nodes and keeps the ones that
  carry one of the group's tags or whose key belonged to the group's user. Tags are in `tags`.
- `POST /api/v1/node/{id}/expire` sets `expiry` to now (the node goes offline); `DELETE /api/v1/node/{id}`
  (404 when gone). Expiring an unknown node answers 500, not 404.
- Policy: `PUT /api/v1/policy {"policy": "<json string>"}` (needs `policy.mode: database`), `GET` answers 500 until one
  is set. `mesh.build_acl` output is accepted as is.
- `tagOwners` does NOT limit what an API-key holder can mint: a key with a tag that no rule owns still registered a
  node carrying that tag. Group isolation therefore rests on Agora only ever minting the group's own tags (it does:
  tags come from `mesh.device_tag/server_tag`, never from user input) and on the generated ACL.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import httpx

from .mesh import MeshError, MeshNode, MeshProvider, PreAuthKey, device_tag, server_tag, user_name


class HeadscaleProvider(MeshProvider):
    name = "headscale"

    def __init__(self, base_url: str, api_key: str, transport: httpx.BaseTransport | None = None,
                 timeout: float = 20.0):
        self.client = httpx.Client(base_url=base_url.rstrip("/"), transport=transport, timeout=timeout,
                                   headers={"Authorization": f"Bearer {api_key}"})
        self._user_ids: dict[str, str] = {}

    def _req(self, method: str, path: str, ok404: bool = False, **kw) -> dict:
        try:
            r = self.client.request(method, path, **kw)
        except httpx.HTTPError as exc:
            raise MeshError(f"headscale {method} {path} unreachable: {type(exc).__name__}") from None
        if ok404 and r.status_code == 404:
            return {}
        if r.status_code >= 400:
            raise MeshError(f"headscale {method} {path} -> {r.status_code}")  # never include headers or bodies
        try:
            return r.json() if r.content else {}
        except ValueError:
            raise MeshError(f"headscale {method} {path} answered non-JSON") from None

    # ---- users ---------------------------------------------------------------------------------------------

    def _find_user(self, name: str) -> str | None:
        for u in self._req("GET", "/api/v1/user", params={"name": name}).get("users") or []:
            if u.get("name") == name and u.get("id"):
                return str(u["id"])
        return None

    def _user_id(self, group_id: str, create: bool = False) -> str:
        name = user_name(group_id)
        if name in self._user_ids:
            return self._user_ids[name]
        uid = self._find_user(name)
        if uid is None and create:
            uid = str((self._req("POST", "/api/v1/user", json={"name": name}).get("user") or {}).get("id") or "")
            uid = uid or self._find_user(name)
        if not uid:
            raise MeshError("group has no mesh user")
        self._user_ids[name] = uid
        return uid

    def ensure_group(self, group_id: str) -> str:
        self._user_id(group_id, create=True)
        return user_name(group_id)

    # ---- pre-auth keys -------------------------------------------------------------------------------------

    def create_key(self, group_id: str, kind: str, ttl: timedelta) -> PreAuthKey:
        if kind not in ("device", "server"):
            raise MeshError("kind must be device or server")
        tag = server_tag(group_id) if kind == "server" else device_tag(group_id)
        exp = datetime.now(UTC) + ttl
        d = self._req("POST", "/api/v1/preauthkey", json={
            "user": self._user_id(group_id), "reusable": False, "ephemeral": False,
            "expiration": exp.strftime("%Y-%m-%dT%H:%M:%SZ"), "aclTags": [tag]}).get("preAuthKey") or {}
        if not d.get("key") or not d.get("id"):
            raise MeshError("headscale returned no key")
        return PreAuthKey(str(d["id"]), d["key"], exp, [tag])

    def expire_key(self, group_id: str, key: str) -> None:
        """`key` is the key id Agora stored (optionally `id:<n>`). The secret itself is never stored, so never sent."""
        kid = str(key).removeprefix("id:")
        if not kid.isdigit():
            raise MeshError("expire_key needs the key id")
        self._req("POST", "/api/v1/preauthkey/expire", json={"id": kid})

    def list_keys(self, group_id: str) -> list[dict]:
        """The group's keys without secrets: id, used, expiration, tags (Headscale masks the secret anyway)."""
        name = user_name(group_id)
        out = []
        for k in self._req("GET", "/api/v1/preauthkey").get("preAuthKeys") or []:
            if (k.get("user") or {}).get("name") == name:
                out.append({"id": str(k.get("id")), "used": bool(k.get("used")), "expiration": k.get("expiration"),
                            "tags": list(k.get("aclTags") or []), "expired": _is_past(k.get("expiration"))})
        return out

    # ---- nodes ---------------------------------------------------------------------------------------------

    def list_nodes(self, group_id: str) -> list[MeshNode]:
        name, tags = user_name(group_id), {device_tag(group_id), server_tag(group_id)}
        out = []
        for n in self._req("GET", "/api/v1/node").get("nodes") or []:
            node_tags = list(n.get("tags") or n.get("forcedTags") or n.get("validTags") or [])
            key = n.get("preAuthKey") or {}
            owner = (n.get("user") or {}).get("name", "")
            if not (tags & set(node_tags) or owner == name or (key.get("user") or {}).get("name") == name):
                continue
            out.append(MeshNode(str(n.get("id")), n.get("name", ""), owner, node_tags,
                                str(key.get("id") or "") or None, _is_past(n.get("expiry")),
                                (n.get("ipAddresses") or [None])[0]))
        return out

    def node(self, node_id: str) -> dict | None:
        return self._req("GET", f"/api/v1/node/{node_id}", ok404=True).get("node")

    def expire_node(self, node_id: str) -> None:
        self._req("POST", f"/api/v1/node/{node_id}/expire")

    def delete_node(self, node_id: str) -> None:
        self._req("DELETE", f"/api/v1/node/{node_id}", ok404=True)  # already gone is fine

    # ---- policy --------------------------------------------------------------------------------------------

    def set_policy(self, policy: dict) -> None:
        self._req("PUT", "/api/v1/policy", json={"policy": json.dumps(policy)})

    def get_policy(self) -> dict | None:
        try:
            raw = self._req("GET", "/api/v1/policy").get("policy")
        except MeshError:
            return None  # Headscale answers 500 until a policy has been set
        return json.loads(raw) if raw else None


def _is_past(ts: str | None) -> bool:
    if not ts:
        return False
    try:
        t = datetime.fromisoformat(str(ts))
    except ValueError:
        return False
    if t.tzinfo is None:
        t = t.replace(tzinfo=UTC)
    return t <= datetime.now(UTC)
