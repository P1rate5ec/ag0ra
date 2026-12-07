"""Mesh: ACL isolation, Headscale client (mock transport), device keys, member removal, rented-server mesh default."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import yaml
from sqlalchemy import select

from agora.core import groups
from agora.core.groups import create_group
from agora.modules.workspaces import mesh, ownserver, templates
from agora.modules.workspaces.models import MeshDevice, Workspace
from tests.conftest import auth

from .conftest import create_body
from .test_own_server import Machine, active_server, enrol, heartbeat, start, token_of  # noqa: F401


@pytest.fixture(autouse=True)
def fake_mesh(monkeypatch):
    m = mesh.FakeMeshProvider()
    mesh.set_mesh_provider(m)
    monkeypatch.setenv("AGORA_FLAG_OWN_SERVER", "1")
    yield m
    mesh.set_mesh_provider(None)


# ---- ACL -------------------------------------------------------------------------------------------------

def test_acl_isolates_groups():
    a, b = "grpAAAA1111", "grpBBBB2222"
    pol = mesh.build_acl([a, b])
    da, sa, db_, sb = mesh.device_tag(a), mesh.server_tag(a), mesh.device_tag(b), mesh.server_tag(b)
    # inside a group
    assert mesh.acl_allows(pol, da, sa, 443) and mesh.acl_allows(pol, da, da, 5000)
    assert mesh.acl_allows(pol, sa, da, 5000) and mesh.acl_allows(pol, db_, sb, 22)
    # only the workspace ports towards the server
    assert not mesh.acl_allows(pol, da, sa, 5432)
    # never across groups, in either direction, for any port
    for src in (da, sa):
        for dst in (db_, sb):
            for port in (22, 80, 443, 5000):
                assert not mesh.acl_allows(pol, src, dst, port) and not mesh.acl_allows(pol, dst, src, port)
    # no wildcard source or destination anywhere
    assert all("*" not in r["src"] and not any(d.startswith("*") for d in r["dst"]) for r in pol["acls"])
    assert pol["tagOwners"][da] == [f"{mesh.user_name(a)}@"]
    json.dumps(pol)  # valid JSON


def test_acl_default_deny_and_deterministic():
    assert mesh.build_acl(["a1"]) == mesh.build_acl(["a1", "a1"])
    assert mesh.build_acl([]) == {"tagOwners": {}, "acls": []}
    assert not mesh.acl_allows(mesh.build_acl([]), "tag:g-x", "tag:s-x", 22)


def test_slug_is_safe():
    assert mesh.user_name("A_b-C!d") == "g-abcd"
    with pytest.raises(mesh.MeshError):
        mesh.group_slug("!!!")


def test_sync_policy_pushes_live_groups_only(client, team, db, fake_mesh):
    active_server(client, team)
    pol = ownserver.sync_policy(db)
    assert fake_mesh.policy == pol and mesh.device_tag(team["group"].id) in pol["tagOwners"]


# ---- Headscale client (mock transport, never the network) --------------------------------------------------

def test_headscale_client_calls():
    """Shapes recorded from a live Headscale v0.29.7 (see headscale.py and test_live_headscale.py)."""
    seen = []
    users: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((req.method, req.url.path, json.loads(req.content) if req.content else None))
        assert req.headers["authorization"] == "Bearer KEY"
        if req.url.path == "/api/v1/user" and req.method == "GET":
            return httpx.Response(200, json={"users": users})
        if req.url.path == "/api/v1/user" and req.method == "POST":
            users.append({"id": "7", "name": json.loads(req.content)["name"]})
            return httpx.Response(200, json={"user": users[-1]})
        if req.url.path == "/api/v1/preauthkey":
            return httpx.Response(200, json={"preAuthKey": {"id": "9", "key": "hskey-auth-123", "aclTags": ["tag:g-grpx"]}})
        if req.url.path == "/api/v1/node":
            tagged = {"id": "4", "name": "d-1", "user": {"id": "2147455555", "name": "tagged-devices"},
                      "tags": ["tag:g-grpx"], "preAuthKey": {"id": "9", "user": {"id": "7", "name": "g-grpx"}},
                      "expiry": None, "ipAddresses": ["100.64.0.1"]}
            other = {"id": "5", "name": "x", "user": {"name": "tagged-devices"}, "tags": ["tag:g-other"],
                     "preAuthKey": {"id": "1", "user": {"name": "g-other"}}, "expiry": "2020-01-01T00:00:00.5Z"}
            return httpx.Response(200, json={"nodes": [tagged, other]})
        return httpx.Response(200, json={})

    hs = mesh.HeadscaleProvider("https://hs.test", "KEY", httpx.MockTransport(handler))
    assert hs.ensure_group("grp-x") == "g-grpx"
    k = hs.create_key("grp-x", "device", timedelta(minutes=15))
    assert k.key == "hskey-auth-123" and k.id == "9"
    body = next(b for m, p, b in seen if p == "/api/v1/preauthkey")
    assert body["reusable"] is False and body["aclTags"] == ["tag:g-grpx"] and body["user"] == "7"
    assert body["expiration"].endswith("Z")
    nodes = hs.list_nodes("grp-x")
    assert len(nodes) == 1 and nodes[0].key_id == "9" and nodes[0].tags == ["tag:g-grpx"]
    assert nodes[0].ip == "100.64.0.1" and not nodes[0].expired
    hs.expire_key("grp-x", "9")
    assert ("POST", "/api/v1/preauthkey/expire", {"id": "9"}) in seen
    with pytest.raises(mesh.MeshError):
        hs.expire_key("grp-x", "hskey-auth-secret")  # never sends a secret
    hs.expire_node("4")
    hs.set_policy(mesh.build_acl(["grp-x"]))
    assert ("POST", "/api/v1/node/4/expire", None) in seen
    put = next(b for m, p, b in seen if m == "PUT")
    assert json.loads(put["policy"])["acls"]


def test_headscale_delete_is_idempotent_and_unreachable_is_meshError():
    hs = mesh.HeadscaleProvider("https://hs.test", "K", httpx.MockTransport(lambda r: httpx.Response(404)))
    hs.delete_node("3")

    def boom(req):
        raise httpx.ConnectError("down")

    hs = mesh.HeadscaleProvider("https://hs.test", "K", httpx.MockTransport(boom))
    with pytest.raises(mesh.MeshError):
        hs.list_nodes("g1")


def test_headscale_error_leaks_nothing():
    hs = mesh.HeadscaleProvider("https://hs.test", "SECRETKEY", httpx.MockTransport(lambda r: httpx.Response(500)))
    with pytest.raises(mesh.MeshError) as e:
        hs.ensure_group("g")
    assert "SECRETKEY" not in str(e.value)


def test_real_providers_need_explicit_enable(monkeypatch):
    mesh.set_mesh_provider(None)
    with pytest.raises(mesh.MeshError):
        mesh.get_mesh_provider("headscale")
    with pytest.raises(mesh.MeshError):
        mesh.get_mesh_provider("tailscale").create_key("g", "device", timedelta(minutes=1))


# ---- device keys -----------------------------------------------------------------------------------------

def test_device_key_short_lived_single_use(client, team, db, fake_mesh):
    ws_id, _ = active_server(client, team)
    r = client.post(f"/v1/workspaces/{ws_id}/mesh/devices", json={"label": "laptop"}, headers=auth(team["member"]))
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["single_use"] and d["auth_key"].startswith("fake-secret")
    key_id = db.execute(select(MeshDevice).where(MeshDevice.kind == "device")).scalar_one().key_id
    assert "auth_key" not in str(db.execute(select(MeshDevice).where(MeshDevice.kind == "device")).scalar_one().__dict__)
    exp = datetime.fromisoformat(d["expires_at"])
    assert timedelta(minutes=10) < exp - datetime.now(UTC) <= timedelta(minutes=15)
    fake_mesh.join(key_id, d["node_name"])
    with pytest.raises(mesh.MeshError):
        fake_mesh.join(key_id, "second-device")  # single use
    assert client.post(f"/v1/workspaces/{ws_id}/mesh/devices", json={}, headers=auth(team["outsider"])).status_code == 403
    assert len(client.get(f"/v1/workspaces/{ws_id}/mesh/devices", headers=auth(team["member"])).json()["devices"]) == 1
    assert client.get(f"/v1/workspaces/{ws_id}/mesh/devices", headers=auth(team["outsider"])).status_code == 403


def test_device_limit_and_workspace_must_be_up(client, team):
    r = start(client, team)
    ws_id = r.json()["workspace"]["id"]
    assert client.post(f"/v1/workspaces/{ws_id}/mesh/devices", json={}, headers=auth(team["member"])).status_code == 409
    enrol(client, ws_id, token_of(r), Machine())
    from agora.core import db as core_db
    from agora.modules.workspaces.models import Workspace as W

    s = core_db.session_factory()()
    s.get(W, ws_id).state = "active"
    s.commit()
    s.close()
    for _ in range(ownserver.MAX_DEVICES_PER_MEMBER):
        assert client.post(f"/v1/workspaces/{ws_id}/mesh/devices", json={}, headers=auth(team["member"])).status_code == 201
    assert client.post(f"/v1/workspaces/{ws_id}/mesh/devices", json={}, headers=auth(team["member"])).status_code == 409


def test_revoke_device_owner_or_admin_only(client, team, db, fake_mesh):
    ws_id, _ = active_server(client, team)
    d = client.post(f"/v1/workspaces/{ws_id}/mesh/devices", json={"label": "phone"}, headers=auth(team["member"])).json()
    g = team["group"].id
    from agora.core.groups import add_member

    other = team["outsider"]
    add_member(db, g, other.id)
    db.commit()
    url = f"/v1/workspaces/{ws_id}/mesh/devices/{d['device_id']}"
    assert client.delete(url, headers=auth(other)).status_code == 403
    assert client.delete(url, headers=auth(team["member"])).status_code == 200
    db.expire_all()
    assert db.get(MeshDevice, d["device_id"]).state == "revoked"


# ---- member removal --------------------------------------------------------------------------------------

def test_member_left_expires_their_nodes_only(client, team, db, fake_mesh):
    ws_id, _ = active_server(client, team)
    mem, adm = team["member"], team["admin"]
    nodes = {}
    for who, label in ((mem, "laptop"), (mem, "phone"), (adm, "admin-laptop")):
        d = client.post(f"/v1/workspaces/{ws_id}/mesh/devices", json={"label": label}, headers=auth(who)).json()
        key_id = db.execute(select(MeshDevice).where(MeshDevice.node_name == d["node_name"])).scalar_one().key_id
        nodes[label] = fake_mesh.join(key_id, d["node_name"])
    groups.remove_member(db, team["group"].id, mem.id)  # publishes group.member_left -> handler
    db.commit()
    assert nodes["laptop"].expired and nodes["phone"].expired and not nodes["admin-laptop"].expired
    states = {d.label: d.state for d in db.execute(select(MeshDevice).where(MeshDevice.kind == "device")).scalars()}
    assert states == {"laptop": "revoked", "phone": "revoked", "admin-laptop": "pending"}
    # a pending (never used) key is dead too
    assert all(k["expired"] for kid, k in fake_mesh.keys.items()
               if kid in {d.key_id for d in db.execute(select(MeshDevice).where(MeshDevice.label == "laptop")).scalars()})


def test_member_left_other_group_untouched(client, team, db, fake_mesh, make_user):
    ws_id, _ = active_server(client, team)
    d = client.post(f"/v1/workspaces/{ws_id}/mesh/devices", json={}, headers=auth(team["member"])).json()
    other_group = create_group(db, "Other", team["admin"].id, [team["member"].id])
    db.commit()
    groups.remove_member(db, other_group.id, team["member"].id)
    db.commit()
    assert db.get(MeshDevice, d["device_id"]).state == "pending"


def test_member_left_survives_mesh_failure(client, team, db, fake_mesh, monkeypatch):
    ws_id, _ = active_server(client, team)
    client.post(f"/v1/workspaces/{ws_id}/mesh/devices", json={}, headers=auth(team["member"]))
    monkeypatch.setattr(fake_mesh, "expire_key", lambda *a: (_ for _ in ()).throw(mesh.MeshError("down")))
    groups.remove_member(db, team["group"].id, team["member"].id)
    db.commit()
    assert db.execute(select(MeshDevice).where(MeshDevice.kind == "device")).scalar_one().state == "revoked"


# ---- rented servers join the mesh by default -------------------------------------------------------------

def render(access, mesh_cfg=None):
    return templates.render_cloud_init(workspace_id="w1", template="mix", hostname="ws-w1.mesh.test",
                                       recipients=["age1xyz"], upload_rules=[], access=access, mesh=mesh_cfg)


def test_public_mode_unchanged():
    doc = yaml.safe_load(render("public"))
    assert any("80/tcp" in str(c) for c in doc["runcmd"]) and "agora-mesh-join" not in render("public")


def test_mesh_mode_closes_public_ports():
    text = render("mesh", {"login_server": "https://hs.test", "node_name": "ws-w1", "auth_key": "ONE-TIME"})
    doc = yaml.safe_load(text)
    cmds = str(doc["runcmd"])
    assert "80/tcp" not in cmds and "443/tcp" not in cmds and "agora-mesh-join" in cmds
    compose = next(f for f in doc["write_files"] if f["path"].endswith("docker-compose.yml"))["content"]
    assert "${AGORA_MESH_IP}:443:443" in compose and '"443:443"' not in compose
    caddy = next(f for f in doc["write_files"] if f["path"].endswith("Caddyfile"))["content"]
    assert "auto_https off" in caddy and "http://ws-w1.mesh.test" in caddy
    assert any(f["path"] == "/run/agora/mesh-authkey" for f in doc["write_files"])
    assert "PRIVATE KEY" not in text


def test_mesh_mode_needs_settings():
    with pytest.raises(ValueError):
        render("mesh")
    with pytest.raises(ValueError):
        render("bogus")


def test_rented_workspace_defaults_to_mesh(client, team, pay, vps, db, monkeypatch):
    pay.fund(team["group"].id, 5000)
    r = client.post(f"/v1/workspaces/groups/{team['group'].id}", json=create_body(team["admin"].id),
                    headers=auth(team["admin"]))
    assert r.status_code == 201, r.text
    ud = vps.instances[db.get(Workspace, r.json()["id"]).instance_id]["user_data"]
    assert "agora-mesh-join" in ud and "80/tcp" not in ud
    assert db.execute(select(MeshDevice).where(MeshDevice.kind == "server")).scalar_one().state == "pending"


def test_rented_workspace_public_alternative(client, team, pay, vps, db, monkeypatch):
    monkeypatch.setenv("AGORA_WORKSPACES_ACCESS", "public")
    pay.fund(team["group"].id, 5000)
    r = client.post(f"/v1/workspaces/groups/{team['group'].id}", json=create_body(team["admin"].id),
                    headers=auth(team["admin"]))
    ud = vps.instances[db.get(Workspace, r.json()["id"]).instance_id]["user_data"]
    assert "agora-mesh-join" not in ud and "443/tcp" in ud


def test_rented_falls_back_to_public_if_mesh_down(client, team, pay, vps, db, fake_mesh, monkeypatch):
    monkeypatch.setattr(fake_mesh, "create_key", lambda *a, **k: (_ for _ in ()).throw(mesh.MeshError("down")))
    pay.fund(team["group"].id, 5000)
    r = client.post(f"/v1/workspaces/groups/{team['group'].id}", json=create_body(team["admin"].id),
                    headers=auth(team["admin"]))
    assert r.status_code == 201
    assert "443/tcp" in vps.instances[db.get(Workspace, r.json()["id"]).instance_id]["user_data"]


def test_acl_example_file_matches_generator():
    from pathlib import Path

    ex = json.loads((Path(__file__).resolve().parents[3] / "infra" / "headscale" / "acl.example.json").read_text())
    ex.pop("_comment")
    assert ex == mesh.build_acl(["aaaa1111", "bbbb2222"])
