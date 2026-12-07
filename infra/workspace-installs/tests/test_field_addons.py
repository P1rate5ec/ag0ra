"""Field add-ons from the 2026-12 field audit: filtered by field, always optional, licence-server consent.

Run: python3 -m pytest infra/workspace-installs/tests -q
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
import test_agora_install as base
from test_agora_install import HERE, ai, audit, build_catalog, fake_installed


@pytest.fixture
def env(tmp_path):
    return base.env.__wrapped__(tmp_path)


@pytest.fixture(scope="module")
def catalog() -> dict:
    return build_catalog.build()


def test_audit_additions_are_only_ever_optional(catalog):
    added = {tid for tid, t in catalog["tools"].items() if t["from"] == "audit"}
    assert len(added) >= 140
    installed_by_default = {tid for b in catalog["bundles"].values() for tid in b["tools"]}
    assert not added & installed_by_default
    offered = {tid for b in catalog["bundles"].values() for tid in b["optional"]}
    assert added <= offered, sorted(added - offered)  # every addition is reachable from some field's bundle


def test_builder_refuses_an_audit_tool_in_default_tools(catalog):
    bundles = {"recommended": [], "bundles": [{"id": "x", "label": "x", "summary": "x", "tools": ["fiji"]}]}
    with pytest.raises(ValueError, match="may only be optional"):
        build_catalog.validate(catalog["tools"], bundles)


def test_new_bundles_have_fields_and_nothing_new_is_recommended(catalog):
    for bid in ("scientific-python", "build-hpc", "bioimage", "neuroimaging", "clinical-research", "omics-ms",
                "research-data", "hdl-eda"):
        b = catalog["bundles"][bid]
        assert b["tools"] == [] and b["optional"] and b["fields"][0] == b["field"]
        assert bid not in catalog["recommended"]


def test_link_outs_have_no_install_and_no_check(catalog):
    for tid in ("graphpad-prism", "origin", "affinity", "igor-pro", "zemax", "chemdraw"):
        r = catalog["tools"][tid]["recipe"]
        assert r["method"] == "guided" and r["link_out"] and r["check"] is None, tid


def test_astro_catalog_tools_split(catalog):
    assert "astro-catalog-tools" not in catalog["tools"]
    assert {"source-extractor", "topcat"} <= set(catalog["bundles"]["astronomy"]["tools"])


def test_all_optional_bundle_installs_nothing_until_named(env):
    out = ai(env, "plan", "bioimage").stdout
    assert "every tool is optional" in out and "Will install 0 tool(s)" in out
    out = ai(env, "plan", "bioimage", "napari").stdout
    assert "install  napari" in out and "privacy (napari)" in out


def test_field_bundles_install_defaults_only(env):
    ai(env, "apply", "astronomy", "--yes")
    got = set(fake_installed(env))
    assert {"astropy-stack", "source-extractor", "topcat"} <= got
    assert not got & {"photutils", "emcee", "heasoft"}  # optional additions stay off


def test_list_shows_only_the_workspace_fields(env):
    root = Path(env["AGORA_INSTALL_ROOT"])
    (root / "etc/agora").mkdir(parents=True)
    (root / "etc/agora/workspace.json").write_text(json.dumps({"fields": ["biology"]}))
    out = ai(env, "list").stdout
    assert "bioimage" in out and "biology " in out and "essentials" in out
    assert "astronomy" not in out and "marketing" not in out and "hdl-eda" not in out
    assert "hdl-eda" in ai(env, "list", "--all").stdout
    assert "hdl-eda" in ai(env, "list", "--field", "engineering").stdout


def test_link_out_is_reported_not_installed(env):
    out = ai(env, "plan", "graphpad-prism").stdout
    assert "link " in out and "not available on Linux" in out and "Will install 0" in out


def test_licence_server_needs_logged_consent(env):
    p = ai(env, "licence-server", "matlab", "27000@lic.example.edu", "--env", "MLM_LICENSE_FILE", ok=False)
    assert p.returncode != 0 and "--admin-allows" in p.stderr
    p = ai(env, "licence-server", "matlab", "27000@lic.example.edu", "--env", "PATH", "--admin-allows", "x", ok=False)
    assert p.returncode != 0 and "--env must be one of" in p.stderr
    p = ai(env, "licence-server", "matlab", "27000@lic;rm -rf /", "--env", "MLM_LICENSE_FILE", "--admin-allows", "x",
           ok=False)
    assert p.returncode != 0
    out = ai(env, "licence-server", "matlab", "27000@lic.example.edu", "--env", "MLM_LICENSE_FILE",
             "--admin-allows", "Vultr, Canada").stdout
    assert "did not open any route" in out
    prof = (Path(env["AGORA_PROFILE_DIR"]) / "agora-licence-matlab.sh").read_text()
    assert "export MLM_LICENSE_FILE=27000@lic.example.edu" in prof
    ev = [e for e in audit(env) if e["event"] == "licence_consent"]
    assert ev and ev[0]["statement"].endswith("from Vultr, Canada") and ev[0]["server"] == "27000@lic.example.edu"


def test_restrict_only_touches_opt(env):
    p = ai(env, "restrict", "/etc", "vasp-users", ok=False)
    assert p.returncode != 0 and "/opt" in p.stderr
    out = ai(env, "restrict", "/opt/vasp", "vasp-users").stdout
    assert "chmod -R o-rwx,g-w /opt/vasp" in out
    assert any(e["event"] == "restrict" for e in audit(env))


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck not installed")
def test_licence_helpers_shellcheck_clean():
    assert subprocess.run(["shellcheck", "-x", str(HERE / "lib/licence.sh")], check=False).returncode == 0
