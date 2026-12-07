"""Remote executor: the API signs job envelopes, a separate execution worker verifies them before touching Docker
(fake Docker client, in-process transport with a JSON round trip; no network, no daemon)."""
import copy
import hashlib
import json

import pytest

from agora.core.groups import create_group
from agora.modules.neutralground import api, jobspec, provider
from agora.modules.neutralground.config import NgSettings
from agora.modules.neutralground.container import ContainerGroundProvider
from agora.modules.neutralground.docker_client import FakeDockerClient
from agora.modules.neutralground.executor_worker import ExecutionWorker, executor_problems, make_handler
from agora.modules.neutralground.remote import RemoteGroundError, RemoteGroundProvider

IMAGE = "python@sha256:" + "a" * 64
CODE, DATA = b"print('hi')\n", b"x,y\n1,2\n"


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def job(spec, argv):
    return 0, {"answer.json": b'{"ok": true}'}


@pytest.fixture
def keys():
    return jobspec.generate_keypair()


@pytest.fixture
def rig(tmp_path, keys):
    priv, pub = keys
    docker = FakeDockerClient(job=job)
    ground = ContainerGroundProvider(docker, NgSettings(work_dir=str(tmp_path / "ng"), image=IMAGE, timeout_s=30))
    worker = ExecutionWorker(ground, pub, IMAGE)
    wire: list[dict] = []

    def transport(env):
        wire.append(env)
        return json.loads(json.dumps(worker.handle(json.loads(json.dumps(env)))))

    remote = RemoteGroundProvider(transport, priv, IMAGE)
    provider.set_provider(remote)
    yield {"worker": worker, "remote": remote, "docker": docker, "ground": ground, "wire": wire, "priv": priv,
           "work": tmp_path / "ng"}
    provider.set_provider(None)


def test_sealed_job_runs_through_the_worker_and_wipes(rig):
    res = api.sealed_job({"a": {"code.py": CODE}, "b": {"data.csv": DATA}}, ["python", "/in/a/code.py"],
                         purpose="test", output_files=["answer.json"])
    assert res["status"] == "succeeded" and res["outputs"] == {"answer.json": b'{"ok": true}'}
    assert res["provider"] == "remote" and res["destroyed"]
    assert rig["remote"].sent == ["provision", "stage", "stage", "run", "read_output", "destroy"]
    assert not any(rig["work"].iterdir())  # per-job directory gone after the job
    run_env = next(e for e in rig["wire"] if e["op"] == "run")
    body = run_env["body"]
    assert body["inputs"] == {"a": [sha(CODE)], "b": [sha(DATA)]} and body["inputs_exact"] is True
    assert body["code_sha256"] == jobspec.code_hash(["python", "/in/a/code.py"]) and body["image"] == IMAGE
    assert body["output_schema"]["files"] == ["answer.json"] and body["budget"]["max_runs"] == 1
    assert run_env["exp"] > run_env["iat"] and run_env["sig"]
    assert rig["docker"].started and rig["docker"].started[0].image == IMAGE


def test_session_run_through_remote_executor(rig, db, make_user):
    a, b = make_user("A"), make_user("B")
    ga, gb = create_group(db, "Lab A", a.id), create_group(db, "Lab B", b.id)
    db.commit()
    s = api.open_session(db, ga.id, gb.id, a.id, "joint")
    sid = api.accept_session(db, s["session_id"], b.id)["session_id"]
    api.submit_manifest(db, sid, ga.id, a.id, [{"name": "code.py", "sha256": sha(CODE)}])
    api.submit_manifest(db, sid, gb.id, b.id, [{"name": "data.csv", "sha256": sha(DATA)}])
    api.stage_input(db, sid, ga.id, a.id, "code.py", CODE)
    api.stage_input(db, sid, gb.id, b.id, "data.csv", DATA)
    r = api.run_job(db, sid, a.id, ["python", "/in/a/code.py"])
    assert r["status"] == "succeeded" and [o["name"] for o in r["outputs"]] == ["answer.json"]
    body = next(e for e in rig["wire"] if e["op"] == "run")["body"]
    assert body["inputs"] == {"a": [sha(CODE)], "b": [sha(DATA)]} and body["inputs_exact"] is False
    eid = r["outputs"][0]["export_id"]
    api.sign_export(db, eid, a.id)
    api.sign_export(db, eid, b.id)
    assert api.released_output(db, eid, b.id) == ("answer.json", b'{"ok": true}')
    api.wipe(db, sid, a.id)
    assert not any(rig["work"].iterdir())


def _signed(rig, op, body, **kw):
    return jobspec.sign(op, body, rig["priv"], 300, **kw)


def test_worker_refuses_forged_expired_replayed_and_tampered(rig, keys):
    w = rig["worker"]
    ref = rig["remote"].provision("oneshot:x", [], 1)["ref"]
    other_priv, _ = jobspec.generate_keypair()
    forged = jobspec.sign("destroy", {"ref": ref}, other_priv, 300)
    assert "bad signature" in w.handle(forged)["error"]
    expired = _signed(rig, "destroy", {"ref": ref}, now=1_000_000)
    assert "expired" in w.handle(expired)["error"]
    too_long = jobspec.sign("destroy", {"ref": ref}, rig["priv"], 100_000)
    assert "window" in w.handle(too_long)["error"]
    good = _signed(rig, "stage", {"ref": ref, "slot": "a", "name": "x", "sha256": sha(b"x"),
                                  "data_b64": "eA=="})
    assert w.handle(copy.deepcopy(good))["ok"]
    assert "already used" in w.handle(good)["error"]  # replay
    tampered = _signed(rig, "stage", {"ref": ref, "slot": "a", "name": "y", "sha256": sha(b"y"), "data_b64": "eQ=="})
    tampered["body"]["data_b64"] = "eg=="
    assert "bad signature" in w.handle(tampered)["error"]
    lying = _signed(rig, "stage", {"ref": ref, "slot": "a", "name": "z", "sha256": sha(b"other"), "data_b64": "eg=="})
    assert "signed hash" in w.handle(lying)["error"]
    assert not w.handle({"op": "destroy"})["ok"]


def _run_body(ref, **over):
    b = jobspec.run_body(ref, "run1", ["python", "/in/a/x"], IMAGE, {"a": [sha(b"x")], "b": []}, True,
                         {"files": None, "max_total_bytes": 1000}, 30)
    b.update(over)
    return b


def test_worker_checks_the_job_spec(rig):
    w = rig["worker"]
    ref = rig["remote"].provision("oneshot:x", [], 1)["ref"]
    rig["remote"].stage(ref, "a", "x", b"x")
    cases = {
        "code hash": _run_body(ref, command=["sh", "-c", "curl evil"]),
        "schema": _run_body(ref, output_schema={"files": None, "max_total_bytes": 10**9}),
        "different image": _run_body(ref, image="python:3.12-alpine"),
        "budget": _run_body(ref, limits={"timeout_s": 100_000}),
        "error": _run_body(ref, inputs={"a": [sha(b"not staged")], "b": []}),  # staged inputs do not match
    }
    for want, body in cases.items():
        res = w.handle(_signed(rig, "run", body))
        assert not res["ok"] and want.split()[0] in res["error"], (want, res)
    assert not rig["docker"].started  # nothing ran
    ok = w.handle(_signed(rig, "run", _run_body(ref)))
    assert ok["ok"] and ok["result"]["status"] == "succeeded"


def test_extra_staged_input_blocks_the_run(rig):
    ref = rig["remote"].provision("oneshot:x", [], 1)["ref"]
    rig["remote"].stage(ref, "a", "x", b"x")
    rig["remote"].stage(ref, "b", "smuggled", b"secret of b")
    with pytest.raises(RemoteGroundError):
        rig["remote"].run(ref, "run1", ["python"], 30, inputs={"a": [sha(b"x")], "b": []}, inputs_exact=True)
    assert not rig["docker"].started


def test_output_schema_rejects_unexpected_files(rig):
    rig["docker"].job = lambda spec, argv: (0, {"answer.json": b"{}", "leak.txt": b"other side's data"})
    res = api.sealed_job({"a": {"x": b"x"}}, ["python"], purpose="t", output_files=["answer.json"])
    assert res["status"] == "output_rejected" and res["outputs"] == {}
    assert not any(rig["work"].iterdir())


def test_remote_run_requires_input_hashes(rig):
    ref = rig["remote"].provision("oneshot:x", [], 1)["ref"]
    with pytest.raises(RemoteGroundError):
        rig["remote"].run(ref, "r", ["python"], 30)


def test_executor_problems():
    pinned = NgSettings(provider="container", image=IMAGE, job_verify_key="k")
    assert executor_problems(pinned, True) == []
    assert executor_problems(pinned, True, role="api")
    assert executor_problems(NgSettings(provider="container", job_verify_key="k"), True)  # unpinned
    assert executor_problems(NgSettings(provider="container", image=IMAGE), True)  # no verify key
    assert executor_problems(NgSettings(provider="container", image=IMAGE, job_verify_key="k",
                                        job_signing_key="s"), True)  # holds the signing key


def test_http_handler_round_trip(rig):
    import threading
    from http.server import ThreadingHTTPServer

    import httpx

    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(rig["worker"], 1 << 20))
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        url = f"http://127.0.0.1:{srv.server_address[1]}"
        env = _signed(rig, "provision", {"kind": "oneshot:", "ttl_days": 1})
        r = httpx.post(url + "/execute", json=env, timeout=5, trust_env=False)
        assert r.json()["ok"] and r.json()["result"]["ref"].startswith("ngjob")
        assert httpx.post(url + "/other", json={}, timeout=5, trust_env=False).status_code == 404
    finally:
        srv.shutdown()


def test_executor_entrypoint_installs_log_redaction(monkeypatch):
    from agora.core import http
    from agora.modules.neutralground import executor_worker

    order: list[str] = []
    monkeypatch.setattr(http, "install_log_redaction", lambda: order.append("redact"))

    def stop() -> None:
        order.append("build")
        raise RuntimeError("stop before serving")

    monkeypatch.setattr(executor_worker, "build_worker", stop)
    with pytest.raises(RuntimeError, match="stop before serving"):
        executor_worker.main()
    assert order == ["redact", "build"]
