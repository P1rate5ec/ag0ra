"""Production refusals (digest pin, control plane driving Docker), kill switches, and per-job plaintext cleanup."""
import hashlib
import os
import sys
import time
import types

import pytest
from fastapi import HTTPException

from agora.core import config
from agora.core.config import Settings, image_is_pinned
from agora.core.groups import create_group
from agora.modules.neutralground import api, provider
from agora.modules.neutralground.config import NgSettings
from agora.modules.neutralground.container import ContainerGroundProvider
from agora.modules.neutralground.docker_client import FakeDockerClient

PINNED = "python@sha256:" + "b" * 64
NG_OK = {"neutralground_provider": "container", "neutralground_image": PINNED, "neutralground_executor": "remote",
         "neutralground_executor_url": "https://exec.internal:8790", "neutralground_job_signing_key": "x"}


def ng_problems(**kw) -> list[str]:
    return [p for p in Settings(env="production", **kw).problems() if "NEUTRALGROUND" in p]


def test_digest_pin_detection():
    assert image_is_pinned(PINNED) and image_is_pinned("python:3.12", "sha256:" + "c" * 64)
    assert not image_is_pinned("python:3.12-alpine") and not image_is_pinned("python@sha256:short")
    assert NgSettings(image=PINNED).image_pinned() and not NgSettings().image_pinned()


def test_production_settings_checks():
    assert ng_problems(**NG_OK) == []
    assert any("pinned by digest" in p for p in ng_problems(**{**NG_OK, "neutralground_image": "python:3.12"}))
    local = {**NG_OK, "neutralground_executor": "local"}
    assert any("must not drive Docker" in p for p in ng_problems(**local))  # role defaults to api
    assert any("must not drive Docker" in p for p in ng_problems(**local, role="worker"))
    assert ng_problems(**local, role="executor") == []
    assert ng_problems(**{**NG_OK, "neutralground_job_signing_key": ""})
    assert not any("pinned" in p or "drive Docker" in p for p in ng_problems())  # fake: other check
    assert Settings(env="dev").problems() == []


@pytest.fixture
def prod_env(monkeypatch):
    def set_env(**env):
        monkeypatch.setenv("AGORA_ENV", "production")
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        config.get_settings.cache_clear()
    yield set_env
    monkeypatch.undo()
    config.get_settings.cache_clear()
    provider.set_provider(None)


def test_build_provider_refuses_unpinned_and_local_docker_in_production(prod_env):
    prod_env(AGORA_NEUTRALGROUND_PROVIDER="container")
    with pytest.raises(ValueError, match="pinned"):
        provider.build_provider()
    prod_env(AGORA_NEUTRALGROUND_IMAGE=PINNED)
    with pytest.raises(ValueError, match="AGORA_ROLE=executor"):
        provider.build_provider()
    prod_env(AGORA_NEUTRALGROUND_EXECUTOR="remote", AGORA_NEUTRALGROUND_EXECUTOR_URL="https://exec.internal",
             AGORA_NEUTRALGROUND_JOB_SIGNING_KEY="eA==")
    assert provider.build_provider().name == "remote"


def test_create_app_refuses_production_api_driving_docker(prod_env):
    from agora.main import create_app

    prod_env(AGORA_NEUTRALGROUND_PROVIDER="container", AGORA_NEUTRALGROUND_IMAGE=PINNED)
    with pytest.raises(RuntimeError, match="must not drive Docker"):
        create_app()


# ---- per-job plaintext ----------------------------------------------------------------------------------
@pytest.fixture
def cprov(tmp_path):
    p = ContainerGroundProvider(FakeDockerClient(job=lambda s, a: (0, {"answer.json": b"{}"})),
                                NgSettings(work_dir=str(tmp_path / "ng")))
    provider.set_provider(p)
    yield p
    provider.set_provider(None)


def test_oneshot_dir_is_per_job_and_wiped_even_on_failure(cprov, tmp_path):
    seen = []
    cprov.client.job = lambda spec, argv: (seen.append(spec.mounts[0].host_path), (0, {"answer.json": b"{}"}))[1]
    api.sealed_job({"a": {"s.txt": b"secret"}}, ["python"], purpose="t")
    api.sealed_job({"a": {"s.txt": b"secret"}}, ["python"], purpose="t")
    assert len(set(seen)) == 2 and all("/ngjob" in p for p in seen)  # a fresh directory per job
    assert not any((tmp_path / "ng").iterdir())
    cprov.client.fail_start = True
    with pytest.raises(Exception):  # noqa: B017 - any start failure
        api.sealed_job({"a": {"s.txt": b"secret"}}, ["python"], purpose="t")
    assert not any((tmp_path / "ng").iterdir())


def test_sweep_removes_stale_oneshot_dirs_only(cprov, tmp_path, db):
    old = cprov.provision("oneshot:crashed", [], 1)["ref"]
    session_ground = cprov.provision("session-1", [], 1)["ref"]
    fresh = cprov.provision("oneshot:running", [], 1)["ref"]
    cprov.stage(old, "a", "s.txt", b"left behind")
    past = time.time() - 10_000
    os.utime(tmp_path / "ng" / old, (past, past))
    os.utime(tmp_path / "ng" / session_ground, (past, past))
    assert api.sweep_stale_grounds(db) == 1
    left = {p.name for p in (tmp_path / "ng").iterdir()}
    assert left == {session_ground, fresh}


# ---- kill switches --------------------------------------------------------------------------------------
@pytest.fixture
def switches(monkeypatch):
    on: set[str] = set()
    tw = types.ModuleType("agora.modules.tripwire.api")
    tw.switch_on = lambda db, name: name in on  # type: ignore[attr-defined]
    pkg = types.ModuleType("agora.modules.tripwire")
    pkg.api = tw  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "agora.modules.tripwire", pkg)
    monkeypatch.setitem(sys.modules, "agora.modules.tripwire.api", tw)
    return on


def _paused(fn, *a, **kw):
    with pytest.raises(HTTPException) as e:
        fn(*a, **kw)
    assert e.value.status_code == 503 and e.value.detail == "paused by operator"


def test_kill_switches(cprov, switches, db, make_user):
    a, b = make_user("A"), make_user("B")
    ga, gb = create_group(db, "Lab A", a.id), create_group(db, "Lab B", b.id)
    db.commit()
    sid = api.accept_session(db, api.open_session(db, ga.id, gb.id, a.id, "j")["session_id"], b.id)["session_id"]
    code = b"print(1)"
    api.submit_manifest(db, sid, ga.id, a.id, [{"name": "c.py", "sha256": hashlib.sha256(code).hexdigest()}])
    switches.add("execution")
    _paused(api.sealed_job, {"a": {"x": b"x"}}, ["python"], purpose="t")
    _paused(api.sealed_job, {"a": {"x": b"x"}}, ["python"], purpose="t", db=db)
    _paused(api.stage_input, db, sid, ga.id, a.id, "c.py", code)
    _paused(api.run_job, db, sid, a.id, ["python"])
    assert not cprov.client.started
    switches.clear()
    api.stage_input(db, sid, ga.id, a.id, "c.py", code)
    r = api.run_job(db, sid, a.id, ["python", "/in/a/c.py"])
    eid = r["outputs"][0]["export_id"]
    api.sign_export(db, eid, a.id)
    switches.add("exports")
    _paused(api.sign_export, db, eid, b.id)
    switches.clear()
    api.sign_export(db, eid, b.id)
    switches.add("exports")
    _paused(api.released_output, db, eid, a.id)
    switches.clear()
    assert api.released_output(db, eid, a.id) == ("answer.json", b"{}")
