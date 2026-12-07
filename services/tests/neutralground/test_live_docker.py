"""Real containers. Skipped unless AGORA_LIVE_DOCKER=1 and a Docker daemon answers. Uses python:3.12-alpine
(pulled from Docker Hub on first run) and containers named agora-ng-*."""
import json
import os
import shutil

import pytest

from agora.modules.neutralground.config import NgSettings
from agora.modules.neutralground.container import ContainerGroundProvider
from agora.modules.neutralground.docker_client import DockerCLIClient

pytestmark = pytest.mark.skipif(
    os.environ.get("AGORA_LIVE_DOCKER") != "1" or shutil.which("docker") is None
    or not DockerCLIClient().available(),
    reason="set AGORA_LIVE_DOCKER=1 with a running Docker daemon")

PROBE = r'''
import json, os, socket, sys
r = {"uid": os.getuid(), "inputs": sorted(os.listdir("/in/b"))}
r["data"] = open("/in/b/data.csv").read()
def tries(fn):
    try:
        fn()
        return "ok"
    except OSError as e:
        return type(e).__name__ + ":" + str(e.errno)
def net():
    socket.create_connection(("1.1.1.1", 53), timeout=3).close()
def dns():
    socket.getaddrinfo("registry-1.docker.io", 443)
r["net"] = tries(net)
r["dns"] = tries(dns)
r["ifaces"] = sorted(os.listdir("/sys/class/net"))
r["write_root"] = tries(lambda: open("/etc/agora-pwned", "w").write("x"))
r["write_input"] = tries(lambda: open("/in/b/data.csv", "a").write("x"))
r["write_usr"] = tries(lambda: open("/usr/local/bin/evil", "w").write("x"))
r["write_work"] = tries(lambda: open("/work/scratch", "w").write("x"))
os.makedirs("/out/sub", exist_ok=True)
open("/out/sub/rows.txt", "w").write(str(len(r["data"].splitlines())))
open("/out/result.json", "w").write(json.dumps(r))
'''


@pytest.fixture
def ground(tmp_path):
    p = ContainerGroundProvider(DockerCLIClient(), NgSettings(
        work_dir=str(tmp_path / "ng"), memory_mb=128, timeout_s=60, pids_limit=64))
    info = p.provision("live-session", ["ga", "gb"], 1)
    os.chmod(tmp_path, 0o755)  # pytest tmp dirs are 0700; bind sources live below them
    p.stage(info["ref"], "a", "probe.py", PROBE.encode())
    p.stage(info["ref"], "b", "data.csv", b"x,y\n1,2\n3,4\n")
    yield p, info["ref"]
    ev = p.destroy(info["ref"])
    assert ev["destroyed"]


def test_outputs_come_back_and_the_box_is_sealed(ground):
    p, ref = ground
    res = p.run(ref, "probe", ["python", "/in/a/probe.py"], 60)
    assert res["status"] == "succeeded", res
    outs = {o["name"]: o for o in res["outputs"]}
    assert set(outs) == {"result.json", "sub/rows.txt"}
    assert p.read_output(ref, "probe", "sub/rows.txt") == b"3"
    r = json.loads(p.read_output(ref, "probe", "result.json"))
    assert r["uid"] == 65534 and r["inputs"] == ["data.csv"] and r["data"].startswith("x,y")
    assert r["net"] != "ok" and r["dns"] != "ok", r  # no network from inside
    assert r["ifaces"] == ["lo"]
    assert r["write_root"] == "OSError:30", r  # EROFS: read-only root filesystem
    assert r["write_input"] != "ok" and r["write_usr"] != "ok"
    assert r["write_work"] == "ok"  # the private tmpfs work dir is writable


def test_timeout_kills_a_sleeping_job(ground):
    p, ref = ground
    res = p.run(ref, "sleepy", ["sleep", "300"], 3)
    assert res["status"] == "timeout" and res["outputs"] == []
    assert res["duration_ms"] < 60_000
    out = DockerCLIClient()._run(["ps", "-a", "--filter", f"label=agora.ng.ref={ref}", "--format", "{{.Names}}"])
    assert out.stdout.decode().strip() == ""  # container (and the sleeping process) is gone


def test_memory_limit_enforced(ground):
    p, ref = ground
    res = p.run(ref, "hog", ["python", "-c", "b = bytearray(400 * 1024 * 1024); open('/out/x','w').write('no')"], 60)
    assert res["status"] == "oom", res
    assert res["outputs"] == []


def test_failed_exit_keeps_outputs_held(ground):
    p, ref = ground
    res = p.run(ref, "fail", ["python", "-c", "import sys; open('/out/partial','w').write('p'); sys.exit(3)"], 30)
    assert res["status"] == "failed" and res["exit_code"] == 3
    assert [o["name"] for o in res["outputs"]] == ["partial"]  # still held for approval, never auto-released


def test_pids_limit_enforced(ground):
    p, ref = ground
    code = ("import threading, time\nn = 0\ntry:\n    for _ in range(200):\n"
            "        threading.Thread(target=time.sleep, args=(5,), daemon=True).start(); n += 1\n"
            "except RuntimeError:\n    pass\nopen('/out/n', 'w').write(str(n))\n")
    res = p.run(ref, "pids", ["python", "-c", code], 30)
    assert res["status"] == "succeeded", res
    assert int(p.read_output(ref, "pids", "n")) < 64  # pids_limit=64 for the whole container


def test_image_pinned_by_digest(tmp_path):
    out = DockerCLIClient()._run(["image", "inspect", "--format", "{{index .RepoDigests 0}}", "python:3.12-alpine"])
    digest = out.stdout.decode().strip().split("@", 1)[1]
    p = ContainerGroundProvider(DockerCLIClient(), NgSettings(work_dir=str(tmp_path / "ng"), image_digest=digest))
    info = p.provision("pinned", ["ga", "gb"], 1)
    try:
        assert info["image"].endswith("@" + digest) and info["image_id"].startswith("sha256:")
        os.chmod(tmp_path, 0o755)
        res = p.run(info["ref"], "pin", ["python", "-c", "open('/out/v','w').write('1')"], 30)
        assert res["status"] == "succeeded" and res["image"].endswith(digest)
    finally:
        p.destroy(info["ref"])
    wrong = ContainerGroundProvider(DockerCLIClient(), NgSettings(
        work_dir=str(tmp_path / "ng2"), image_digest="sha256:" + "0" * 64, pull_missing=False))
    with pytest.raises(Exception):  # noqa: B017 - any failure is fine: a wrong pin must not provision
        wrong.provision("bad-pin", ["ga", "gb"], 1)
