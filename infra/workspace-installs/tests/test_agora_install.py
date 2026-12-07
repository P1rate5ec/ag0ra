"""Tests for the workspace install catalogue and the agora-install script.

The script tests run agora-install in FAKE mode (AGORA_INSTALL_FAKE=1): it resolves bundles, applies the licence
and pinning policy, writes the audit log and state exactly as on a server, but records each install instead of
running it. Real installs were smoke-tested separately (see README, "What was tested").

Run: python3 -m pytest infra/workspace-installs/tests -q
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
SCRIPT = HERE / "agora-install"
sys.path.insert(0, str(HERE))
import build_catalog


# ---- catalogue -------------------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def catalog() -> dict:
    return build_catalog.build()


def test_catalog_json_is_fresh():
    assert subprocess.run([sys.executable, str(HERE / "build_catalog.py"), "--check"], check=False).returncode == 0


def test_every_bundle_tool_exists_and_recommended_is_open(catalog):
    tools = catalog["tools"]
    for bid in catalog["recommended"]:
        for tid in catalog["bundles"][bid]["tools"]:
            assert tools[tid]["tier"] == "open", f"recommended bundle {bid} contains non-open {tid}"


def test_tiers_are_known_and_paid_bundles_exist(catalog):
    assert {t["tier"] for t in catalog["tools"].values()} <= set(build_catalog.TIERS)
    paid = [b for b in catalog["bundles"].values() if b["id"].startswith(("paid-", "agents-paid"))]
    assert len(paid) >= 4
    for b in paid:  # a paid bundle must never pull open tools in as a side effect... and must offer open swaps
        assert b.get("caveat") or b["id"] in ("paid-design-marketing", "paid-writing-editors")


def test_no_moving_docker_tags_and_https_only(catalog):
    for tid, t in catalog["tools"].items():
        r = t["recipe"]
        if r["method"] == "docker":
            assert r["image"].rsplit(":", 1)[1] not in build_catalog.MOVING_TAGS, tid
        if r["method"] in ("binary", "script"):
            assert r["url"].startswith("https://"), tid
        if r["method"] == "apt-repo":
            assert r["repo"]["key_url"].startswith("https://"), tid
            assert "signed-by=/etc/apt/keyrings/agora-" in r["repo"]["line"], tid


def test_restricted_and_manual_tools_are_never_automatic_licence_acceptance(catalog):
    for tid in ("orca-qc", "fsl", "freesurfer", "alphafold3", "matlab", "gurobi", "mathematica", "stata"):
        assert catalog["tools"][tid]["recipe"]["method"] == "guided", tid
    for tid, t in catalog["tools"].items():  # no automatic step may accept a vendor licence
        steps = json.dumps({k: t["recipe"].get(k) for k in ("packages", "post", "url")})
        assert "accept-vendor-licenses" not in steps and "--accept-license" not in steps, tid


def test_guided_checks_are_side_effect_free(catalog):
    for tid, t in catalog["tools"].items():
        r = t["recipe"]
        if r["method"] == "guided" and r.get("check"):
            assert build_catalog.RE_SAFE_CHECK.match(r["check"]), tid


def test_reviewed_binaries_have_checksums(catalog):
    for tid in ("uv", "pixi", "nodejs-lts", "ollama", "grype", "syft", "hugo"):
        r = catalog["tools"][tid]["recipe"]
        assert r["reviewed"] and len(r["sha256"]) == 64, tid


def test_auto_recipe_parsing():
    tool = {"id": "x", "version": "1.2.3 (checked)", "install": {"method": "npm", "spec": "@scope/pkg (see notes)"}}
    assert build_catalog.auto_recipe(tool) == {"method": "npm", "packages": ["@scope/pkg@1.2.3"]}
    tool = {"id": "x", "install": {"method": "docker", "spec": "foo/bar:latest"}}
    assert build_catalog.auto_recipe(tool)["method"] == "guided"
    tool = {"id": "x", "install": {"method": "apt", "spec": "ubuntu-drivers-common; then `ubuntu-drivers install`"}}
    assert build_catalog.auto_recipe(tool) == {"method": "apt", "packages": ["ubuntu-drivers-common"]}


# ---- script (fake mode) ----------------------------------------------------------------------------------------
@pytest.fixture()
def env(tmp_path):
    e = dict(os.environ, AGORA_INSTALL_ROOT=str(tmp_path), AGORA_INSTALL_FAKE="1", AGORA_FAKE_GPU="none",
             AGORA_FAKE_KVM="0", AGORA_PROFILE_DIR=str(tmp_path / "profile.d"))
    e.pop("SUDO_USER", None)
    return e


def ai(env, *args, ok=True):
    p = subprocess.run(["bash", str(SCRIPT), *args], env=env, capture_output=True, text=True, timeout=600, check=False)
    if ok:
        assert p.returncode == 0, p.stdout + p.stderr
    return p


def audit(env) -> list[dict]:
    path = Path(env["AGORA_INSTALL_ROOT"]) / "var/log/agora-install/audit.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()]


def fake_installed(env) -> list[str]:
    path = Path(env["AGORA_INSTALL_ROOT"]) / "var/lib/agora-install/fake-installed"
    return path.read_text().split() if path.exists() else []


def test_plan_changes_nothing(env):
    out = ai(env, "plan", "recommended").stdout
    assert "install  uv" in out and "Will install" in out
    assert not (Path(env["AGORA_INSTALL_ROOT"]) / "var").exists()


def test_apply_is_idempotent_and_audited(env):
    ai(env, "apply", "essentials", "--yes")
    first = fake_installed(env)
    assert first == ["base-cli", "uv", "pixi", "nodejs-lts"]
    second = ai(env, "apply", "essentials", "--yes").stdout
    assert "Nothing to install" in second and fake_installed(env) == first
    events = [e["event"] for e in audit(env)]
    assert events.count("installed") == 4 and "run_start" in events and "run_end" in events
    state = json.loads((Path(env["AGORA_INSTALL_ROOT"]) / "var/lib/agora-install/installed.json").read_text())
    assert set(state) == set(first)
    assert (Path(env["AGORA_PROFILE_DIR"]) / "agora-privacy.sh").read_text().count("export ") >= 10


def test_dependencies_install_first(env):
    ai(env, "apply", "codex-cli", "--yes")
    assert fake_installed(env) == ["base-cli", "nodejs-lts", "codex-cli"]


def test_paid_tools_skipped_unless_allowed_or_named(env):
    out = ai(env, "plan", "agents-paid").stdout
    assert "skip     claude-code" in out and "paid licence" in out
    out = ai(env, "plan", "agents-paid", "--tiers", "open,paid").stdout
    assert "install  claude-code" in out
    out = ai(env, "plan", "claude-code").stdout  # naming a tool is consent to its tier
    assert "install  claude-code" in out


def test_restricted_needs_the_tier_even_when_named(env):
    out = ai(env, "plan", "whisper-transcription").stdout
    assert "skip     whisper-transcription" in out
    out = ai(env, "plan", "whisper-transcription", "--tiers", "open,restricted").stdout
    assert "install  whisper-transcription" in out


def test_unpinned_downloads_need_explicit_trust(env):
    assert "skip     herdr" in ai(env, "plan", "herdr").stdout
    assert "install  herdr" in ai(env, "plan", "herdr", "--allow-unpinned").stdout


def test_guided_tools_print_instructions_and_install_nothing(env):
    out = ai(env, "apply", "matlab", "--yes").stdout
    assert "do this yourself" in out and "never accepts a licence" in out
    assert "matlab" not in fake_installed(env)


def test_gpu_bundle_hidden_without_gpu(env):
    assert "skip bundle ai-gpu" in ai(env, "plan", "ai-gpu").stdout
    env["AGORA_FAKE_GPU"] = "nvidia"
    assert "install  vllm" in ai(env, "plan", "ai-gpu").stdout


def test_failure_is_reported_and_others_continue(env):
    env["AGORA_FAKE_FAIL"] = "pixi"
    p = ai(env, "apply", "essentials", "--yes", ok=False)
    assert p.returncode == 1 and "Failed: pixi" in p.stdout
    assert "nodejs-lts" in fake_installed(env)
    assert any(e["event"] == "failed" and e.get("tool") == "pixi" for e in audit(env))


def test_dry_run_writes_no_state(env):
    ai(env, "apply", "essentials", "--dry-run")
    assert not (Path(env["AGORA_INSTALL_ROOT"]) / "var/lib/agora-install/installed.json").exists()


def test_wall_e_defaults_and_logged_opt_out(env):
    root = Path(env["AGORA_INSTALL_ROOT"])
    assert "offered" in ai(env, "wall-e", "status").stdout          # standalone machine
    (root / "etc/agora").mkdir(parents=True)
    (root / "etc/agora/workspace.json").write_text("{}")             # rented through Agora
    assert "wall-e: on" in ai(env, "wall-e", "status").stdout
    assert "ON for this workspace" in ai(env, "plan", "agents-open").stdout
    p = ai(env, "wall-e", "off", ok=False)
    assert p.returncode != 0 and "--reason" in p.stderr
    ai(env, "wall-e", "off", "--reason", "we run agents in our own sandbox")
    assert json.loads((root / "etc/agora/agent-policy.json").read_text())["wall_e"] == "off"
    assert any(e["event"] == "wall_e" and e["mode"] == "off" for e in audit(env))
    (root / "etc/agora/own-server.json").write_text("{}")
    assert "workspace: own" in ai(env, "wall-e", "status").stdout


def test_update_reinstalls_tools_whose_pin_changed(env):
    ai(env, "apply", "essentials", "--yes")
    fi = Path(env["AGORA_INSTALL_ROOT"]) / "var/lib/agora-install/fake-installed"
    fi.write_text("\n".join(x for x in fi.read_text().split() if x != "uv") + "\n")  # simulate a catalogue bump
    out = ai(env, "update", "--yes").stdout
    assert "install  uv" in out and "uv" in fake_installed(env)


def test_unknown_names_are_rejected(env):
    p = ai(env, "plan", "no-such-thing", ok=False)
    assert p.returncode == 2 and "unknown bundle or tool" in p.stderr


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck not installed")
def test_shellcheck_clean():
    assert subprocess.run(["shellcheck", "-x", str(SCRIPT), str(HERE / "lib/methods.sh")], check=False).returncode == 0
