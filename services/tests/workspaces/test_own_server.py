"""Own-server workspaces: enrolment, tokens, signed heartbeats, lifecycle, detach, install script."""
from __future__ import annotations

import base64
import hashlib
import json
import shutil
import subprocess
import time
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import select

from agora.core.errors import Conflict, Forbidden
from agora.core.models import User
from agora.modules.workspaces import lifecycle, mesh, ownserver
from agora.modules.workspaces.models import EnrolmentToken, MeshDevice, OwnServer, Workspace
from tests.conftest import auth

from .conftest import pubkey


@pytest.fixture(autouse=True)
def fake_mesh(monkeypatch):
    m = mesh.FakeMeshProvider()
    mesh.set_mesh_provider(m)
    monkeypatch.setenv("AGORA_FLAG_OWN_SERVER", "1")
    yield m
    mesh.set_mesh_provider(None)


class Machine:
    """What the install script does on the group's machine, in Python."""

    def __init__(self):
        self.sk = Ed25519PrivateKey.generate()
        self.pub = base64.b64encode(self.sk.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
        self.seq = 0

    def sign(self, msg: bytes) -> str:
        return base64.b64encode(self.sk.sign(msg)).decode()

    def proof(self, ws_id: str, token: str) -> str:
        return self.sign(ownserver.enrol_message(ws_id, hashlib.sha256(token.encode()).hexdigest()))

    def beat(self, ws_id: str, body: dict | None = None, ts: int | None = None, seq: int | None = None):
        self.seq = seq if seq is not None else self.seq + 1
        raw = json.dumps(body if body is not None else {"agent_version": "1", "disk_free_gb": 40}).encode()
        ts = int(time.time()) if ts is None else ts
        sig = self.sign(ownserver.heartbeat_message(ws_id, self.seq, ts, raw))
        return raw, {"X-Agora-Seq": str(self.seq), "X-Agora-Timestamp": str(ts), "X-Agora-Signature": sig,
                     "Content-Type": "application/json"}


def decl(**kw):
    d = {"administrator": "Dept IT, Example University", "policy_reference": "SEC-2026-14",
         "attested_environment": True, "attestation_note": "approved by our data office"}
    d.update(kw)
    return d


def enrol_body(team, **kw):
    b = {"template": "mix", "declaration": decl(),
         "admin_keys": [{"user_id": team["admin"].id, "public_key": pubkey()}]}
    b.update(kw)
    return b


def start(client, team, **kw):
    g = team["group"].id
    return client.post(f"/v1/workspaces/groups/{g}/own-server", json=enrol_body(team, **kw), headers=auth(team["admin"]))


def token_of(r) -> str:
    line = next(x for x in r.json()["install_script"].splitlines() if x.startswith("TOKEN="))
    return json.loads(line.removeprefix("TOKEN="))


def enrol(client, ws_id, token, m: Machine, proof_token: str | None = None):
    return client.post(f"/v1/workspaces/own/{ws_id}/enrol", json={
        "token": token, "machine_public_key": m.pub, "proof": m.proof(ws_id, proof_token or token)})


def heartbeat(client, ws_id, m: Machine, **kw):
    raw, headers = m.beat(ws_id, **kw)
    return client.post(f"/v1/workspaces/own/{ws_id}/heartbeat", content=raw, headers=headers)


def active_server(client, team):
    r = start(client, team)
    ws_id = r.json()["workspace"]["id"]
    m = Machine()
    assert enrol(client, ws_id, token_of(r), m).status_code == 200
    assert heartbeat(client, ws_id, m).status_code == 200
    return ws_id, m


# ---- request ---------------------------------------------------------------------------------------------

def test_flag_off_by_default(client, team, monkeypatch):
    monkeypatch.delenv("AGORA_FLAG_OWN_SERVER")
    r = start(client, team)
    assert r.status_code == 404 and r.json()["detail"] == "feature not enabled"


def test_request_enrolment(client, team, db):
    r = start(client, team)
    assert r.status_code == 201, r.text
    body = r.json()
    ws = body["workspace"]
    assert ws["state"] == "enrolling" and ws["provider"] == "own_server" and ws["monthly_price_minor"] == 0
    assert ws["own_server"]["declaration"]["attested_environment"] is True
    assert "verifies nothing" in body["note"] and "does not verify" in ws["own_server"]["agora_verifies_nothing"]
    assert "NIH" in ws["own_server"]["agora_verifies_nothing"]
    row = db.execute(select(EnrolmentToken)).scalar_one()
    assert row.token_hash != token_of(r) and len(row.token_hash) == 64  # only the hash is stored
    assert db.execute(select(OwnServer)).scalar_one().machine_public_key is None


def test_request_rules(client, team, db):
    g = team["group"].id
    h = auth(team["member"])
    assert client.post(f"/v1/workspaces/groups/{g}/own-server", json=enrol_body(team), headers=h).status_code == 403
    assert client.post(f"/v1/workspaces/groups/{g}/own-server", json=enrol_body(team),
                       headers=auth(team["outsider"])).status_code == 403
    assert start(client, team, declaration=decl(administrator=" ")).status_code == 400
    assert start(client, team, platform_fee=True).status_code == 400  # fee flag off
    assert start(client, team, admin_keys=[{"user_id": team["member"].id, "public_key": pubkey()}]).status_code == 400
    bot = User(display_name="Bot", is_agent=True, owner_user_id=team["admin"].id, adult_confirmed=True)
    db.add(bot)
    db.commit()
    assert client.post(f"/v1/workspaces/groups/{g}/own-server", json=enrol_body(team),
                       headers=auth(bot)).status_code in (401, 403)
    assert start(client, team).status_code == 201
    assert start(client, team).status_code == 409  # one live workspace per group


def test_platform_fee_flag(client, team, monkeypatch, db):
    monkeypatch.setenv("AGORA_FLAG_OWN_SERVER_FEE", "1")
    assert start(client, team, platform_fee=True).status_code == 201
    assert db.execute(select(OwnServer)).scalar_one().platform_fee_enabled is True


def test_no_wallet_or_provider_used(client, team, db, pay):
    start(client, team)
    assert pay.charges == {} and pay.balances == {}


# ---- token and enrolment ---------------------------------------------------------------------------------

def test_token_single_use(client, team):
    r = start(client, team)
    ws_id, tok, m = r.json()["workspace"]["id"], token_of(r), Machine()
    ok = enrol(client, ws_id, tok, m)
    assert ok.status_code == 200
    mesh_info = ok.json()["mesh"]
    assert mesh_info["auth_key"] and ok.json()["heartbeat_interval_seconds"] == 300
    assert enrol(client, ws_id, tok, Machine()).status_code == 403  # replay with another machine
    assert enrol(client, ws_id, tok, m).status_code == 403


def test_token_expires(client, db, team):
    r = start(client, team)
    ws_id, tok = r.json()["workspace"]["id"], token_of(r)
    with pytest.raises(Forbidden):
        ownserver.complete_enrolment(db, ws_id, tok, Machine().pub, "x", now=datetime.now(UTC) + timedelta(hours=2))


def test_enrol_needs_key_proof_and_right_workspace(client, team, db):
    r = start(client, team)
    ws_id, tok = r.json()["workspace"]["id"], token_of(r)
    m = Machine()
    assert enrol(client, ws_id, tok, m, proof_token="other-token").status_code == 403  # bad proof of possession
    assert enrol(client, "nope", tok, m).status_code == 403
    assert client.post(f"/v1/workspaces/own/{ws_id}/enrol", json={
        "token": tok, "machine_public_key": "not-a-key", "proof": "x"}).status_code in (400, 403)
    # a failed attempt did not burn the token
    assert enrol(client, ws_id, tok, m).status_code == 200


def test_reissue_invalidates_old_token(client, team):
    r = start(client, team)
    ws_id, old = r.json()["workspace"]["id"], token_of(r)
    r2 = client.post(f"/v1/workspaces/{ws_id}/own-server/token", headers=auth(team["admin"]))
    assert r2.status_code == 200
    new = next(x for x in r2.json()["install_script"].splitlines() if x.startswith("TOKEN="))
    assert enrol(client, ws_id, old, Machine()).status_code == 403
    assert enrol(client, ws_id, json.loads(new.removeprefix("TOKEN=")), Machine()).status_code == 200
    assert client.post(f"/v1/workspaces/{ws_id}/own-server/token", headers=auth(team["admin"])).status_code == 409


def test_enrol_stores_public_key_only(client, team, db, fake_mesh):
    r = start(client, team)
    ws_id, m = r.json()["workspace"]["id"], Machine()
    enrol(client, ws_id, token_of(r), m)
    o = db.execute(select(OwnServer)).scalar_one()
    assert o.machine_public_key == m.pub
    dev = db.execute(select(MeshDevice)).scalar_one()
    assert dev.kind == "server" and "secret" not in str(dev.__dict__)  # the mesh key itself is not stored
    assert mesh.server_tag(team["group"].id) in fake_mesh.keys[dev.key_id]["tags"]


# ---- heartbeat -------------------------------------------------------------------------------------------

def test_first_heartbeat_activates(client, team, db):
    r = start(client, team)
    ws_id, m = r.json()["workspace"]["id"], Machine()
    enrol(client, ws_id, token_of(r), m)
    assert db.get(Workspace, ws_id).state == "enrolling"
    h = heartbeat(client, ws_id, m, body={"agent_version": "1", "disk_free_gb": 40, "secrets": "x",
                                          "services": {"nextcloud": True}})
    assert h.status_code == 200 and h.json()["state"] == "active"
    db.expire_all()
    o = db.execute(select(OwnServer)).scalar_one()
    assert "secrets" not in o.last_report and o.last_report["services"] == {"nextcloud": True}


def test_heartbeat_rejections(client, team, db):
    ws_id, m = active_server(client, team)
    raw, hdr = m.beat(ws_id)
    url = f"/v1/workspaces/own/{ws_id}/heartbeat"
    assert client.post(url, content=raw + b" ", headers=hdr).status_code == 403  # body tampered
    assert client.post(url, content=raw, headers=hdr).status_code == 200
    assert client.post(url, content=raw, headers=hdr).status_code == 403  # replay (same seq)
    assert heartbeat(client, ws_id, m, seq=1).status_code == 403  # old seq
    assert heartbeat(client, ws_id, m, ts=int(time.time()) - 3600).status_code == 403  # stale
    other = Machine()
    other.seq = 50
    assert heartbeat(client, ws_id, other, seq=99).status_code == 403  # wrong key
    assert client.post(url, content=raw, headers={**hdr, "X-Agora-Seq": "999"}).status_code == 403  # header swap
    assert heartbeat(client, "unknown", m).status_code == 403
    assert heartbeat(client, ws_id, m).status_code == 200  # the real machine still works


def test_heartbeat_before_enrolment_rejected(client, team):
    r = start(client, team)
    assert heartbeat(client, r.json()["workspace"]["id"], Machine()).status_code == 403


# ---- lifecycle -------------------------------------------------------------------------------------------

def test_unreachable_and_back(client, team, db):
    ws_id, m = active_server(client, team)
    now = datetime.now(UTC)
    lifecycle.tick(db, now + timedelta(minutes=10))
    db.commit()  # visible to the app's own session (Postgres)
    assert db.get(Workspace, ws_id).state == "active"
    lifecycle.tick(db, now + timedelta(minutes=20))
    db.commit()  # visible to the app's own session (Postgres)
    assert db.get(Workspace, ws_id).state == "unreachable"
    assert heartbeat(client, ws_id, m).status_code == 200
    db.expire_all()
    assert db.get(Workspace, ws_id).state == "active"
    from agora.modules.workspaces.service import events_for

    actions = [e["action"] for e in events_for(db, db.get(Workspace, ws_id))]
    assert actions[-3:] == ["first_heartbeat", "heartbeats_missed", "heartbeat_resumed"]


def test_unreachable_never_auto_detaches(client, team, db):
    ws_id, _ = active_server(client, team)
    lifecycle.tick(db, datetime.now(UTC) + timedelta(days=60))
    db.commit()  # visible to the app's own session (Postgres)
    lifecycle.tick(db, datetime.now(UTC) + timedelta(days=90))
    db.commit()  # visible to the app's own session (Postgres)
    assert db.get(Workspace, ws_id).state == "unreachable"


def test_enrolment_expiry_detaches(client, team, db):
    r = start(client, team)
    ws_id = r.json()["workspace"]["id"]
    lifecycle.tick(db, datetime.now(UTC) + timedelta(minutes=30))
    db.commit()  # visible to the app's own session (Postgres)
    assert db.get(Workspace, ws_id).state == "enrolling"
    lifecycle.tick(db, datetime.now(UTC) + timedelta(hours=2))
    db.commit()  # visible to the app's own session (Postgres)
    assert db.get(Workspace, ws_id).state == "detached"
    # the group can start again
    assert start(client, team).status_code == 201


def test_enrolled_but_never_reported_detaches(client, team, db):
    r = start(client, team)
    ws_id = r.json()["workspace"]["id"]
    enrol(client, ws_id, token_of(r), Machine())
    lifecycle.tick(db, datetime.now(UTC) + timedelta(hours=3))
    db.commit()  # visible to the app's own session (Postgres)
    assert db.get(Workspace, ws_id).state == "detached"


def test_detach_touches_no_data_and_stops_heartbeats(client, team, db, fake_mesh):
    ws_id, m = active_server(client, team)
    fake_mesh.join(db.execute(select(MeshDevice)).scalar_one().key_id, f"ws-{ws_id[:12]}")
    assert client.post(f"/v1/workspaces/{ws_id}/own-server/detach", headers=auth(team["member"])).status_code == 403
    r = client.post(f"/v1/workspaces/{ws_id}/own-server/detach", headers=auth(team["admin"]))
    assert r.status_code == 200 and r.json()["data_untouched"] is True
    db.expire_all()
    ws = db.get(Workspace, ws_id)
    assert ws.state == "detached"
    assert all(n.expired for n in fake_mesh.nodes.values())
    assert not any(c[0] in ("destroy", "delete_node") for c in fake_mesh.calls)
    assert db.execute(select(OwnServer)).scalar_one().machine_public_key is None
    assert heartbeat(client, ws_id, m).status_code == 403
    assert client.post(f"/v1/workspaces/{ws_id}/own-server/detach", headers=auth(team["admin"])).status_code == 200  # idempotent
    with pytest.raises(Conflict):  # detached is terminal
        lifecycle.transition(db, ws, "active", "x")


def test_end_on_own_server_only_detaches(client, team, db):
    ws_id, _ = active_server(client, team)
    from agora.modules.workspaces import service

    service.wipe(db, db.get(Workspace, ws_id), team["admin"].id, "test")
    assert db.get(Workspace, ws_id).state == "detached"


def test_cannot_create_own_server_through_normal_route(client, team, db):
    g = team["group"].id
    from tests.workspaces.conftest import create_body

    r = client.post(f"/v1/workspaces/groups/{g}", json=create_body(team["admin"].id, provider="own_server"),
                    headers=auth(team["admin"]))
    assert r.status_code in (400, 403)


def test_live_workspace_for_group_sees_own(client, team, db):
    from agora.modules.workspaces import api

    start(client, team)
    assert api.workspace_for_group(db, team["group"].id)["provider"] == "own_server"


# ---- install script --------------------------------------------------------------------------------------

def test_install_script_is_valid_and_honest(client, team, tmp_path):
    r = start(client, team, encrypted_volume=False)
    script = r.json()["install_script"]
    p = tmp_path / "install.sh"
    p.write_text(script)
    assert subprocess.run(["bash", "-n", str(p)], capture_output=True, check=False).returncode == 0
    assert "/etc/agora/machine.key" in script and '"manage_firewall": false' in script
    assert "ufw enable" not in script and "ufw default" not in script and "luksFormat" in script
    assert "agora-heartbeat" in script and "agora-detach" in script
    assert '"encrypted_volume": false' in script and "nextcloud" in script
    assert "AGE-SECRET-KEY" not in script and "PRIVATE KEY" not in script
    assert script.count(token_of(r)) == 1  # the token appears once


@pytest.mark.skipif(shutil.which("openssl") is None, reason="needs openssl")
def test_shell_signing_matches_server_verification(tmp_path):
    """The openssl commands in the install/heartbeat scripts produce signatures the server accepts."""
    key = tmp_path / "k.pem"
    subprocess.run(["openssl", "genpkey", "-algorithm", "ed25519", "-out", str(key)], check=True)
    der = subprocess.run(["openssl", "pkey", "-in", str(key), "-pubout", "-outform", "DER"], check=True,
                         capture_output=True).stdout
    pub = base64.b64encode(der[-32:]).decode()
    msg = ownserver.heartbeat_message("ws1", 7, 1700000000, b'{"a":1}')
    (tmp_path / "m").write_bytes(msg)
    sig = subprocess.run(["openssl", "pkeyutl", "-sign", "-inkey", str(key), "-rawin", "-in", str(tmp_path / "m")],
                         check=True, capture_output=True).stdout
    assert ownserver._verify(pub, base64.b64encode(sig).decode(), msg)
    assert not ownserver._verify(pub, base64.b64encode(sig).decode(), msg + b"x")
