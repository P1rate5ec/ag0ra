"""Container provider with the fake Docker client: hardening flags, run/hold/release flow, limits, selection."""
import hashlib
import io
import json
import tarfile
from pathlib import Path

import pytest
from fastapi import HTTPException

from agora.core.groups import create_group
from agora.modules.neutralground import api, provider
from agora.modules.neutralground.config import NgSettings
from agora.modules.neutralground.container import ContainerGroundProvider, GroundError, safe_name
from agora.modules.neutralground.docker_client import ExecResult, FakeDockerClient
from agora.modules.neutralground.models import GroundSession
from tests.conftest import auth

CODE = b"print('hi')\n"
DATA = b"x,y\n1,2\n"


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def job(spec, argv):
    return 0, {"result.json": json.dumps({"rows": 1}).encode(), "sub/notes.txt": b"ok"}


@pytest.fixture
def fake_docker():
    return FakeDockerClient(job=job)


@pytest.fixture
def cprov(tmp_path, fake_docker):
    p = ContainerGroundProvider(fake_docker, NgSettings(work_dir=str(tmp_path / "ng"), timeout_s=30))
    provider.set_provider(p)
    yield p
    provider.set_provider(None)


@pytest.fixture
def world(db, make_user):
    a, b, out = make_user("A admin"), make_user("B admin"), make_user("X")
    ga, gb = create_group(db, "Lab A", a.id), create_group(db, "Lab B", b.id)
    db.commit()
    return {"a": a, "b": b, "out": out, "ga": ga, "gb": gb}


def _open(db, w):
    s = api.open_session(db, w["ga"].id, w["gb"].id, w["a"].id, "joint analysis")
    s = api.accept_session(db, s["session_id"], w["b"].id)
    assert s["status"] == "open" and s["provider"] == "container"
    sid = s["session_id"]
    api.submit_manifest(db, sid, w["ga"].id, w["a"].id, [{"name": "analysis.py", "sha256": sha(CODE)}])
    api.submit_manifest(db, sid, w["gb"].id, w["b"].id, [{"name": "data.csv", "sha256": sha(DATA)}])
    api.stage_input(db, sid, w["ga"].id, w["a"].id, "analysis.py", CODE)
    api.stage_input(db, sid, w["gb"].id, w["b"].id, "data.csv", DATA)
    return sid


def test_spec_is_hardened(cprov, db, world):
    sid = _open(db, world)
    s = db.get(GroundSession, sid)
    args = cprov.build_spec(s.provider_ref, "run1", 30).args()
    joined = " ".join(args)
    for flag in ("--network none", "--read-only", "--cap-drop ALL", "--security-opt no-new-privileges",
                 "--user 65534:65534", "--memory 512m", "--memory-swap 512m", "--pids-limit 128", "--cpus 1.0",
                 "--pull never", "--ipc none"):
        assert flag in joined, flag
    assert "--privileged" not in args and "root" not in args
    assert any(a.startswith("/work:rw,nosuid,nodev,size=") for a in args)
    assert any(a.startswith("/out:rw,nosuid,nodev,noexec,size=50m") for a in args)
    mounts = [a for a in args if a.startswith("type=bind")]
    assert len(mounts) == 2 and all(m.endswith(",readonly") for m in mounts)
    assert args[args.index("--name") + 1].startswith("agora-ng-")


def test_run_holds_outputs_until_both_sign(cprov, fake_docker, db, world):
    w = world
    sid = _open(db, w)
    run = api.run_job(db, sid, w["a"].id, ["python", "/in/a/analysis.py", "/in/b/data.csv"], "row count")
    assert run["status"] == "succeeded" and run["exit_code"] == 0
    assert {o["name"] for o in run["outputs"]} == {"result.json", "sub/notes.txt"}
    assert all("bytes" not in o and "data" not in o for o in run["outputs"])
    assert not fake_docker.running  # container removed after the run
    eid = next(o["export_id"] for o in run["outputs"] if o["name"] == "result.json")
    with pytest.raises(HTTPException) as e:
        api.released_output(db, eid, w["a"].id)
    assert e.value.status_code == 409
    api.sign_export(db, eid, w["a"].id)
    with pytest.raises(HTTPException):
        api.released_output(db, eid, w["b"].id)
    assert api.sign_export(db, eid, w["b"].id)["status"] == "released"
    name, data = api.released_output(db, eid, w["b"].id)
    assert name == "result.json" and json.loads(data) == {"rows": 1}
    with pytest.raises(HTTPException) as e:
        api.released_output(db, eid, w["out"].id)
    assert e.value.status_code == 404
    root = Path(cprov.settings.work_dir)
    assert any(root.iterdir())
    s = api.wipe(db, sid, w["a"].id)
    assert s["status"] == "wiped" and not any(root.iterdir())
    with pytest.raises(HTTPException) as e:
        api.released_output(db, eid, w["a"].id)
    assert e.value.status_code == 409


def test_stage_must_match_manifest_and_own_group(cprov, db, world):
    w = world
    sid = _open(db, w)
    with pytest.raises(HTTPException) as e:
        api.stage_input(db, sid, w["ga"].id, w["a"].id, "analysis.py", b"tampered")
    assert e.value.status_code == 400
    with pytest.raises(HTTPException) as e:
        api.stage_input(db, sid, w["gb"].id, w["a"].id, "data.csv", DATA)
    assert e.value.status_code == 403
    staged = Path(cprov.settings.work_dir).glob("*/in/b/data.csv")
    assert [p.read_bytes() for p in staged] == [DATA]


def test_timeout_and_oom_yield_no_outputs(cprov, fake_docker, db, world):
    w = world
    sid = _open(db, w)
    fake_docker.timeout = True
    run = api.run_job(db, sid, w["a"].id, ["sleep", "999"], timeout_s=1)
    assert run["status"] == "timeout" and run["outputs"] == [] and not fake_docker.running
    fake_docker.timeout, fake_docker.oom = False, True
    run = api.run_job(db, sid, w["b"].id, ["python", "-c", "x=bytearray(10**10)"])
    assert run["status"] == "oom" and run["outputs"] == []
    assert api.session_status(db, sid)["exports"] == []


def test_only_admins_and_humans_run(cprov, db, world, make_user):
    w = world
    sid = _open(db, w)
    with pytest.raises(HTTPException) as e:
        api.run_job(db, sid, w["out"].id, ["true"])
    assert e.value.status_code == 404
    with pytest.raises(HTTPException) as e:
        api.run_job(db, sid, w["a"].id, [])
    assert e.value.status_code == 400


def test_collect_drops_links_and_rejects_traversal(cprov, fake_docker, db, world):
    w = world
    sid = _open(db, w)

    def tar_bytes(entries):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tf:
            for name, kind, data in entries:
                info = tarfile.TarInfo(name)
                if kind == "sym":
                    info.type, info.linkname = tarfile.SYMTYPE, "/etc/shadow"
                    tf.addfile(info)
                else:
                    info.size = len(data)
                    tf.addfile(info, io.BytesIO(data))
        return buf.getvalue()

    real_exec = fake_docker.exec

    def exec_with(entries):
        def _exec(name, argv, timeout_s):
            if argv[:2] == ["tar", "-C"]:
                return ExecResult(0, tar_bytes(entries))
            return real_exec(name, argv, timeout_s)
        return _exec

    fake_docker.exec = exec_with([("./ok.txt", "reg", b"fine"), ("./leak", "sym", b"")])
    run = api.run_job(db, sid, w["a"].id, ["true"])
    assert [o["name"] for o in run["outputs"]] == ["ok.txt"]
    fake_docker.exec = exec_with([("../../escape", "reg", b"x")])
    run = api.run_job(db, sid, w["a"].id, ["true"])
    assert run["status"] == "error" and run["outputs"] == []
    assert not list(Path(cprov.settings.work_dir).rglob("escape"))
    for bad in ("../x", "/etc/passwd", "a/../../b", ""):
        with pytest.raises(GroundError):
            safe_name(bad)
    assert safe_name("./sub/r.json") == "sub/r.json"


def test_image_digest_pin_and_provider_selection(monkeypatch, tmp_path):
    s = NgSettings(image="python:3.12-alpine", image_digest="sha256:" + "1" * 64)
    assert s.image_ref() == "python:3.12-alpine@sha256:" + "1" * 64
    provider.set_provider(None)
    monkeypatch.setenv("AGORA_NEUTRALGROUND_PROVIDER", "container")
    monkeypatch.setenv("AGORA_NEUTRALGROUND_WORK_DIR", str(tmp_path))
    p = provider.build_provider()
    assert p.name == "container" and p.settings.work_dir == str(tmp_path)
    monkeypatch.delenv("AGORA_NEUTRALGROUND_PROVIDER")
    assert provider.build_provider().name == "fake"


def test_provision_failure_marks_failed(tmp_path, db, world):
    provider.set_provider(ContainerGroundProvider(FakeDockerClient(), NgSettings(work_dir=str(tmp_path))))
    try:
        fd = provider.get_provider().client  # type: ignore[attr-defined]
        fd.ensure_image = lambda image, pull: (_ for _ in ()).throw(RuntimeError("no image"))
        s = api.open_session(db, world["ga"].id, world["gb"].id, world["a"].id, "p")
        assert api.accept_session(db, s["session_id"], world["b"].id)["status"] == "failed"
    finally:
        provider.set_provider(None)


def test_routes_with_fake_provider(client, db, world):
    w = world
    fp = provider.FakeGroundProvider(job=lambda inputs, cmd: {"sum.txt": str(len(inputs)).encode()})
    provider.set_provider(fp)
    try:
        r = client.post("/v1/neutralground/sessions", json={"group_a_id": w["ga"].id, "group_b_id": w["gb"].id},
                        headers=auth(w["a"]))
        sid = r.json()["session_id"]
        client.post(f"/v1/neutralground/sessions/{sid}/accept", headers=auth(w["b"]))
        client.post(f"/v1/neutralground/sessions/{sid}/manifest", headers=auth(w["a"]),
                    json={"group_id": w["ga"].id, "items": [{"name": "c.py", "sha256": sha(CODE)}]})
        r = client.post(f"/v1/neutralground/sessions/{sid}/inputs", params={"group_id": w["ga"].id, "name": "c.py"},
                        content=CODE, headers=auth(w["a"]))
        assert r.status_code == 200 and r.json()["slot"] == "a"
        r = client.post(f"/v1/neutralground/sessions/{sid}/runs", json={"command": ["python", "/in/a/c.py"]},
                        headers=auth(w["a"]))
        assert r.status_code == 200, r.text
        eid = r.json()["outputs"][0]["export_id"]
        assert client.get(f"/v1/neutralground/exports/{eid}/content", headers=auth(w["a"])).status_code == 409
        assert len(client.get(f"/v1/neutralground/sessions/{sid}/runs", headers=auth(w["b"])).json()) == 1
        assert client.get(f"/v1/neutralground/sessions/{sid}/runs", headers=auth(w["out"])).status_code == 404
        for u in (w["a"], w["b"]):
            client.post(f"/v1/neutralground/exports/{eid}/sign", headers=auth(u))
        r = client.get(f"/v1/neutralground/exports/{eid}/content", headers=auth(w["b"]))
        assert r.status_code == 200 and r.content == b"1"
    finally:
        provider.set_provider(None)
