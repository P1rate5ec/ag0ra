"""LIVE: render every workspace cloud-init variant and validate it with cloud-init's own validator
(`cloud-init schema`, Ubuntu 24.04's cloud-init in a container), then syntax-check every embedded shell script with
`bash -n`. A real VM boot is out of scope: this proves the user-data is schema-valid, not that it provisions.

Skipped unless `AGORA_LIVE_WS_CLOUDINIT_IMAGE` is set (scripts/live_workspaces.sh builds
infra/live-local/ws/cloudinit.Dockerfile and sets it).
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import os
import subprocess

import pytest
import yaml

from agora.modules.workspaces import installs, templates

IMAGE = os.environ.get("AGORA_LIVE_WS_CLOUDINIT_IMAGE", "")
pytestmark = pytest.mark.skipif(not IMAGE, reason="cloud-init validator image not configured (scripts/live_workspaces.sh)")
RECIPIENT = "age1qyqszqgpqyqszqgpqyqszqgpqyqszqgpqyqszqgpqyqszqgpqyqs3290gq"


def _variants():
    for name in templates.TEMPLATES:
        for access in ("public", "mesh"):
            for encrypted in (True, False):
                yield name, access, encrypted


def _render(name: str, access: str, encrypted: bool) -> str:
    mesh = ({"login_server": "https://hs.example.org", "node_name": "ws-abcdef123456", "auth_key": "hskey-auth-FAKE"}
            if access == "mesh" else None)
    return templates.render_cloud_init(
        workspace_id="abcdef1234567890", template=name, hostname="ws-abcdef123456.ws.example.org",
        recipients=[RECIPIENT], upload_rules=["malware_scan", "strip_metadata", "redact_personal_data"],
        access=access, mesh=mesh, encrypted_volume=encrypted,
        # half the variants carry tool bundles (agora-install, gzip+base64 write_files and a runcmd line)
        installs=installs.validate(bundles=["essentials", "biology"], fields=["biology"], tools=["salmon"])
        if encrypted else None, catalog_url="https://agora.example.org/v1/workspaces/installs/catalog.json")


def _docker(tmp_path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", "run", "--rm", "--network", "none", "-v", f"{tmp_path}:/ci:ro", *args],
                          check=False, capture_output=True, text=True, timeout=300)


def test_live_cloud_init_schema_all_variants(tmp_path):
    names = []
    for name, access, enc in _variants():
        fn = f"{name}-{access}-{'enc' if enc else 'plain'}.yaml"
        text = _render(name, access, enc)
        assert text.startswith("#cloud-config\n")
        (tmp_path / fn).write_text(text)
        names.append(fn)
    script = "set -e; for f in /ci/*.yaml; do cloud-init schema -c \"$f\"; done"
    r = _docker(tmp_path, "--entrypoint", "bash", IMAGE, "-c", script)
    assert r.returncode == 0, (r.stdout + r.stderr)[-3000:]
    assert r.stdout.count("Valid schema") == len(names), r.stdout


def test_live_cloud_init_validator_rejects_bad_config(tmp_path):
    """Control: the validator really validates."""
    (tmp_path / "bad.yaml").write_text("#cloud-config\nruncmd: notalist\npackages: 5\n")
    r = _docker(tmp_path, IMAGE, "schema", "-c", "/ci/bad.yaml")
    assert r.returncode != 0 and "is not of type 'array'" in (r.stdout + r.stderr)


def test_live_embedded_scripts_parse_with_bash(tmp_path):
    n = 0
    for name, access, enc in _variants():
        doc = yaml.safe_load(_render(name, access, enc))
        for f in doc.get("write_files", []):
            content = f.get("content", "")
            if f.get("encoding") == "gz+b64":
                content = gzip.decompress(base64.b64decode(content)).decode()
            if content.startswith("#!") and ("bash" in content.splitlines()[0] or "/sh" in content.splitlines()[0]):
                (tmp_path / f"{name}-{access}-{enc}-{os.path.basename(f['path'])}.sh").write_text(content)
                n += 1
    assert n > 0
    r = _docker(tmp_path, "--entrypoint", "bash", IMAGE, "-c", "set -e; for f in /ci/*.sh; do bash -n \"$f\"; done")
    assert r.returncode == 0, r.stderr[-3000:]


def test_live_gz_b64_files_decode_with_cloud_init(tmp_path):
    """cloud-init's own write_files decoder turns the agora-install entries back into the exact source files."""
    (tmp_path / "ud.yaml").write_text(_render("mix", "public", True))
    code = ("import yaml, hashlib\nfrom cloudinit.config.cc_write_files import extract_contents, "
            "canonicalize_extraction as c\nfor f in yaml.safe_load(open('/ci/ud.yaml'))['write_files']:\n"
            "    if f.get('encoding'):\n"
            "        print(f['path'], hashlib.sha256(extract_contents(f['content'], c(f['encoding']))).hexdigest())\n")
    r = _docker(tmp_path, "--entrypoint", "python3", IMAGE, "-c", code)
    assert r.returncode == 0, r.stderr[-2000:]
    got = dict(line.split() for line in r.stdout.splitlines())
    src = installs.installs_dir()
    want = {dest: hashlib.sha256((src / rel).read_bytes()).hexdigest() for rel, dest, _ in installs.INSTALL_SCRIPTS}
    assert got == want
