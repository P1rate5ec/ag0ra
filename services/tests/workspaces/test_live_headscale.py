"""LIVE: Agora's Headscale client against a real Headscale (v0.29.7) with a real Tailscale client registering.

Skipped unless `AGORA_LIVE_WS_HEADSCALE_URL` is set. `scripts/live_workspaces.sh` starts Headscale and a userspace
`tailscaled` container (infra/live-local/workspaces.yml), creates a short-lived API key with the headscale CLI and
sets AGORA_LIVE_WS_HEADSCALE_URL / _API_KEY, AGORA_LIVE_WS_LOGIN_SERVER (URL the client container uses) and
AGORA_LIVE_WS_TAILNODE (that container's name). Each registration restarts the client container (tmpfs state).
"""
from __future__ import annotations

import json
import os
import subprocess
import time
import uuid
from datetime import timedelta

import pytest

from agora.core.groups import create_group
from agora.modules.workspaces import mesh
from agora.modules.workspaces.headscale import HeadscaleProvider
from agora.modules.workspaces.models import Workspace
from tests.conftest import auth

URL = os.environ.get("AGORA_LIVE_WS_HEADSCALE_URL", "")
pytestmark = pytest.mark.skipif(not URL, reason="live Headscale not configured (scripts/live_workspaces.sh)")
NODE = os.environ.get("AGORA_LIVE_WS_TAILNODE", "agora-live-ws-tailnode-1")
LOGIN = os.environ.get("AGORA_LIVE_WS_LOGIN_SERVER", "http://headscale:8080")


def _hs(key: str | None = None) -> HeadscaleProvider:
    return HeadscaleProvider(URL, key or os.environ["AGORA_LIVE_WS_HEADSCALE_API_KEY"])


def _join(auth_key: str, hostname: str) -> None:
    """A real machine joins: fresh tailscaled, then `tailscale up` with the key Agora minted."""
    subprocess.run(["docker", "restart", NODE], check=True, capture_output=True, timeout=60)
    for _ in range(30):
        if subprocess.run(["docker", "exec", NODE, "tailscale", "status"], check=False,
                          capture_output=True).returncode in (0, 1):
            break
        time.sleep(0.5)
    r = subprocess.run(["docker", "exec", NODE, "tailscale", "up", f"--login-server={LOGIN}",
                        f"--auth-key={auth_key}", f"--hostname={hostname}", "--timeout=60s"],
                       check=False, capture_output=True, text=True, timeout=90)
    assert r.returncode == 0, r.stderr[-500:]


def _backend_state() -> str:
    r = subprocess.run(["docker", "exec", NODE, "tailscale", "status", "--json"], check=False,
                       capture_output=True, text=True)
    return json.loads(r.stdout or "{}").get("BackendState", "")


def _wait(pred, seconds: float = 20.0) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.5)
    return False


def test_live_keys_nodes_policy_expire_delete():
    hs = _hs()
    gid, other = f"live{uuid.uuid4().hex[:10]}", f"live{uuid.uuid4().hex[:10]}"
    assert hs.ensure_group(gid) == mesh.user_name(gid)
    assert hs.ensure_group(gid) == mesh.user_name(gid)  # idempotent
    hs.ensure_group(other)

    policy = mesh.build_acl([gid, other])
    hs.set_policy(policy)
    assert hs.get_policy() == policy

    key = hs.create_key(gid, "server", timedelta(minutes=30))
    assert key.key.startswith("hskey-auth-") and key.tags == [mesh.server_tag(gid)]
    listed = {k["id"]: k for k in hs.list_keys(gid)}
    assert listed[key.id]["used"] is False and listed[key.id]["tags"] == [mesh.server_tag(gid)]
    assert key.key not in json.dumps(hs.list_keys(gid))  # Headscale masks secrets; we never echo them

    _join(key.key, f"ws-{gid}")
    nodes = hs.list_nodes(gid)
    assert len(nodes) == 1, nodes
    n = nodes[0]
    assert n.name == f"ws-{gid}" and n.tags == [mesh.server_tag(gid)] and n.key_id == key.id
    assert n.ip and n.ip.startswith("100.64.") and not n.expired
    assert hs.list_nodes(other) == []  # nodes are matched to their own group only
    assert {k["id"]: k for k in hs.list_keys(gid)}[key.id]["used"] is True  # single use

    spare = hs.create_key(gid, "device", timedelta(minutes=15))
    hs.expire_key(gid, spare.id)
    assert {k["id"]: k for k in hs.list_keys(gid)}[spare.id]["expired"] is True

    hs.expire_node(n.id)
    assert hs.list_nodes(gid)[0].expired
    assert _wait(lambda: _backend_state() == "NeedsLogin"), _backend_state()  # the machine is logged out

    hs.delete_node(n.id)
    assert hs.list_nodes(gid) == [] and hs.node(n.id) is None
    hs.delete_node(n.id)  # already gone: no error


def test_live_wrong_api_key_is_refused():
    with pytest.raises(mesh.MeshError) as e:
        _hs("hskey-api-not-a-real-key").ensure_group("liveany")
    assert "not-a-real-key" not in str(e.value)


def test_live_member_device_through_agora_routes(db, make_user, client, monkeypatch):
    """The real Agora flow: a member asks for a device key (route), a machine joins with it, removing the device
    (route) expires the node in Headscale."""
    monkeypatch.setenv("AGORA_MESH_PROVIDER", "headscale")
    monkeypatch.setenv("AGORA_HEADSCALE_URL", URL)
    monkeypatch.setenv("AGORA_HEADSCALE_API_KEY", os.environ["AGORA_LIVE_WS_HEADSCALE_API_KEY"])
    monkeypatch.setenv("AGORA_HEADSCALE_PUBLIC_URL", LOGIN)
    monkeypatch.setenv("AGORA_WORKSPACES_ENABLE_REAL_PROVIDER", "1")
    mesh.set_mesh_provider(None)
    assert isinstance(mesh.get_mesh_provider(), HeadscaleProvider)

    a, b = make_user("A"), make_user("B")
    g = create_group(db, "Lab", a.id, [b.id])
    ws = Workspace(group_id=g.id, created_by=a.id, region="ams", plan="p", template="base",
                   monthly_price_minor=500, state="active")
    db.add(ws)
    db.commit()
    r = client.post(f"/v1/workspaces/{ws.id}/mesh/devices", json={"label": "laptop"}, headers=auth(b))
    assert r.status_code == 201, r.text
    dev = r.json()
    assert dev["single_use"] and dev["login_server"] == LOGIN

    _join(dev["auth_key"], dev["node_name"])
    hs = _hs()
    nodes = [n for n in hs.list_nodes(g.id) if n.name == dev["node_name"]]
    assert len(nodes) == 1 and nodes[0].tags == [mesh.device_tag(g.id)] and not nodes[0].expired

    r = client.delete(f"/v1/workspaces/{ws.id}/mesh/devices/{dev['device_id']}", headers=auth(b))
    assert r.status_code == 200
    assert next(n for n in hs.list_nodes(g.id) if n.name == dev["node_name"]).expired
    assert _wait(lambda: _backend_state() == "NeedsLogin"), _backend_state()
    for n in hs.list_nodes(g.id):
        hs.delete_node(n.id)
