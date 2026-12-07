"""Tool bundles (agora-install) wired into workspace creation, cloud-init and the own-server script."""
from __future__ import annotations

import base64
import gzip
import hashlib
import json
import shutil
import subprocess

import pytest
import yaml

from agora.modules.workspaces import installs, lifecycle, mesh
from agora.modules.workspaces.models import Workspace
from agora.modules.workspaces.ownscript import render_install_script
from agora.modules.workspaces.templates import render_cloud_init
from tests.conftest import auth

from .conftest import create_body, pubkey

URL = "https://agora.example.org/v1/workspaces/installs/catalog.json"
MESH = {"login_server": "https://hs.example.org", "node_name": "ws-abcdef123456", "auth_key": "hskey-auth-FAKE"}
SIZE_BUDGET = 60_000  # bytes; provider user-data limits (Vultr assumed ~64 KiB, see docs/ASSUMPTIONS.md)


def _render(sel: dict | None, access: str = "mesh") -> str:
    return render_cloud_init(workspace_id="abcdef1234567890", template="mix", hostname="ws-x.example.org",
                             recipients=["age1x"] * 5, upload_rules=["malware_scan", "strip_metadata"],
                             access=access, mesh=MESH if access == "mesh" else None, installs=sel, catalog_url=URL)


def _files(out: str) -> dict:
    return {f["path"]: f for f in yaml.safe_load(out)["write_files"]}


def test_validate_against_catalog():
    sel = installs.validate(bundles=["essentials", "biology"], fields=["biology"], tools=["salmon"])
    assert sel == {"fields": ["biology"], "bundles": ["essentials", "biology"], "tools": ["salmon"],
                   "with_optional": False, "tiers": ["open"]}
    assert installs.validate() == {}
    assert installs.validate(bundles=["recommended"])["bundles"] == ["recommended"]
    for bad in ({"bundles": ["nope"]}, {"fields": ["astrology"]}, {"bundles": ["essentials"], "tools": ["salmon"]},
                {"tools": ["salmon"]}, {"bundles": ["essentials"], "tiers": ["gratis"]},
                {"bundles": ["x"] * 31}):
        with pytest.raises(ValueError):
            installs.validate(**bad)
    assert "biology" in installs.known_fields() and "general" in installs.known_fields()


def test_apply_argv():
    assert installs.apply_argv({}) == []
    sel = installs.validate(bundles=["bioimage"], tools=["fiji"], with_optional=True, tiers=["open", "paid"])
    assert installs.apply_argv(sel) == ["agora-install", "apply", "--yes", "--tiers", "open,paid", "--with-optional",
                                        "bioimage", "fiji"]


def test_cloud_init_carries_scripts_conf_and_fields():
    sel = installs.validate(bundles=["essentials", "biology"], fields=["biology"], tools=["salmon"])
    out = _render(sel)
    assert len(out.encode()) < SIZE_BUDGET, len(out)
    files = _files(out)
    src = installs.installs_dir()
    for rel, path, perm in installs.INSTALL_SCRIPTS:
        f = files[path]
        assert f["encoding"] == "gz+b64" and f["permissions"] == perm
        assert gzip.decompress(base64.b64decode(f["content"])) == (src / rel).read_bytes()
    assert json.loads(files["/etc/agora/workspace.json"]["content"])["fields"] == ["biology"]
    conf = json.loads(files["/etc/agora/installs.json"]["content"])
    assert conf["catalog_sha256"] == hashlib.sha256((src / "catalog.json").read_bytes()).hexdigest()
    assert conf["catalog_url"] == URL and conf["allow_http"] is False
    assert conf["bundles"] == ["essentials", "biology"] and conf["tools"] == ["salmon"]
    assert "catalog.json" not in " ".join(files)  # the catalogue is downloaded at boot, not embedded
    doc = yaml.safe_load(out)
    runcmd = [" ".join(c) for c in doc["runcmd"]]
    i_setup = runcmd.index("/usr/local/sbin/agora-setup")
    i_boot = next(i for i, c in enumerate(runcmd) if "agora-install-bootstrap" in c)
    assert i_boot > i_setup and runcmd[i_boot].startswith("systemd-run")
    assert "curl" in doc["packages"]


def test_cloud_init_without_bundles_installs_nothing():
    out = _render(None, access="public")
    files = _files(out)
    assert "/usr/local/sbin/agora-install" in files  # the tool is there for admins to use later
    assert not any("agora-install-bootstrap" in " ".join(c) for c in yaml.safe_load(out)["runcmd"])
    assert json.loads(files["/etc/agora/workspace.json"]["content"])["fields"] == []


def test_http_catalog_url_only_for_localhost():
    sel = installs.validate(bundles=["essentials"])
    assert json.loads(installs.server_conf(sel, "http://localhost:8000/x"))["allow_http"] is True
    assert json.loads(installs.server_conf(sel, "http://agora.example.org/x"))["allow_http"] is False


@pytest.mark.skipif(not shutil.which("bash"), reason="bash missing")
def test_embedded_scripts_parse(tmp_path):
    files = _files(_render(installs.validate(bundles=["essentials"])))
    for path in ("/usr/local/sbin/agora-install", "/usr/local/sbin/agora-install-bootstrap",
                 "/usr/local/lib/agora-install/methods.sh", "/usr/local/lib/agora-install/licence.sh"):
        f = files[path]
        body = gzip.decompress(base64.b64decode(f["content"])).decode() if f.get("encoding") else f["content"]
        p = tmp_path / path.rsplit("/", 1)[1]
        p.write_text(body)
        r = subprocess.run(["bash", "-n", str(p)], capture_output=True, text=True, check=False)
        assert r.returncode == 0, (path, r.stderr)


def _own_script(sel):
    return render_install_script(workspace_id="w" * 16, template="mix", hostname="ws-w.mesh.test", node_name="ws-w",
                                 recipients=["age1x"], upload_rules=[], encrypted_volume=False, data_volume_gb=20,
                                 agora_url="https://agora.example.org/", login_server="https://hs.example.org",
                                 token="tok", installs=sel)


def test_own_server_script_runs_bootstrap_last(tmp_path):
    script = _own_script(installs.validate(bundles=["essentials"], fields=["math"]))
    assert "\n/usr/local/sbin/agora-install-bootstrap ||" in script
    assert script.index("agora-install-bootstrap ||") > script.index("/usr/local/sbin/agora-heartbeat ||")
    assert '"wall_e": "offered"' in script and "/etc/agora/own-server.json" in script
    assert "AI_VERSION=" in script  # decoded: the script is readable, not base64
    assert URL in script and '"fields": ["math"]' in script
    p = tmp_path / "own.sh"
    p.write_text(script)
    assert subprocess.run(["bash", "-n", str(p)], capture_output=True, check=False).returncode == 0
    assert "agora-install-bootstrap ||" not in _own_script(None)


# ---- routes -------------------------------------------------------------------------------------------------

def test_catalog_endpoint_lists_bundles_and_fields(client, team):
    assert "installs" not in client.get("/v1/workspaces/catalog", headers=auth(team["member"])).json()
    body = client.get("/v1/workspaces/catalog?installs=true", headers=auth(team["member"])).json()["installs"]
    assert "biology" in body["fields"] and set(body["base_fields"]) == set(installs.BASE_FIELDS)
    b = next(x for x in body["bundles"] if x["id"] == "bioimage")
    assert b["tools"] == [] and b["optional"] and all(t in body["tools"] for t in b["optional"])
    assert body["tools"]["salmon"]["tier"] and body["catalog_sha256"] == installs.catalog_sha256()


def test_raw_catalog_is_public_and_pinned(client):
    r = client.get("/v1/workspaces/installs/catalog.json")
    assert r.status_code == 200
    assert hashlib.sha256(r.content).hexdigest() == r.headers["x-catalog-sha256"] == installs.catalog_sha256()


def test_create_with_bundles_reaches_user_data(client, team, pay, vps, db):
    pay.fund(team["group"].id, 5000)
    g = team["group"].id
    bad = create_body(team["admin"].id, bundles=["nope"])
    assert client.post(f"/v1/workspaces/groups/{g}", json=bad, headers=auth(team["admin"])).status_code == 400
    body = create_body(team["admin"].id, bundles=["essentials", "biology"], fields=["biology"], tools=["salmon"])
    r = client.post(f"/v1/workspaces/groups/{g}", json=body, headers=auth(team["admin"]))
    assert r.status_code == 201, r.text
    ws = r.json()
    assert ws["installs"]["bundles"] == ["essentials", "biology"] and ws["installs"]["tools"] == ["salmon"]
    user_data = next(iter(vps.instances.values()))["user_data"]
    conf = json.loads(_files(user_data)["/etc/agora/installs.json"]["content"])
    assert conf["bundles"] == ["essentials", "biology"]
    assert conf["catalog_url"].endswith("/v1/workspaces/installs/catalog.json")
    assert db.get(Workspace, ws["id"]).installs["fields"] == ["biology"]


def test_own_server_enrol_with_bundles(client, team, monkeypatch):
    monkeypatch.setenv("AGORA_FLAG_OWN_SERVER", "1")
    mesh.set_mesh_provider(mesh.FakeMeshProvider())
    try:
        body = {"template": "mix", "declaration": {"administrator": "Lab IT"}, "bundles": ["essentials"],
                "fields": ["physics"], "admin_keys": [{"user_id": team["admin"].id, "public_key": pubkey()}]}
        r = client.post(f"/v1/workspaces/groups/{team['group'].id}/own-server", json=body,
                        headers=auth(team["admin"]))
        assert r.status_code == 201, r.text
        assert "/usr/local/sbin/agora-install-bootstrap ||" in r.json()["install_script"]
        assert r.json()["workspace"]["installs"]["fields"] == ["physics"]
    finally:
        mesh.set_mesh_provider(None)


def test_catalog_url_follows_public_url(monkeypatch):
    monkeypatch.setenv("AGORA_PUBLIC_URL", "https://agora.example.net/")
    assert lifecycle._catalog_url() == "https://agora.example.net/v1/workspaces/installs/catalog.json"
