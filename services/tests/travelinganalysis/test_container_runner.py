"""Traveling Analysis with the ContainerRunner: the sealed archive really runs next to the owner's data in a
locked container (fake Docker client executing the job on the host; real Docker in the live tests), and the table
still goes through schema enforcement, small-cell suppression and the owner's release."""
import hashlib
import io
import tarfile
from pathlib import Path

import pytest

from agora.core.groups import create_group
from agora.modules.neutralground import provider
from agora.modules.neutralground.config import NgSettings
from agora.modules.neutralground.container import ContainerGroundProvider
from agora.modules.neutralground.docker_client import FakeDockerClient
from agora.modules.travelinganalysis import api, runner, service, store
from tests.conftest import auth
from tests.ngapps_support import host_exec_job, live, live_provider

MANIFEST = {"language": "python", "entrypoint": "pkg/score.py",
            "output_schema": {"columns": [{"name": "site", "type": "category"}, {"name": "n", "type": "count"},
                                          {"name": "auc", "type": "float"}],
                              "max_rows": 10, "max_columns": 3, "max_bytes": 4096}}
SCORE = b"""import csv, json, os, sys
from collections import defaultdict
rows = list(csv.DictReader(open(os.path.join(sys.argv[1], "heldout.csv"))))
by = defaultdict(list)
for r in rows:
    by[r["site"]].append(float(r["score"]) > 0.5 and r["label"] == "1")
print(json.dumps({"columns": ["site", "n", "auc"],
                  "rows": [[s, len(v), round(sum(v) / len(v), 3)] for s, v in sorted(by.items())]}))
"""
NOISY = b"""import os, sys
print(open(os.path.join(sys.argv[1], "heldout.csv")).read())
"""
DATA = "site,score,label\n" + "north,0.9,1\n" * 12 + "north,0.2,0\n" * 3 + "south,0.8,1\n" * 2


def tgz(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


@pytest.fixture
def world(db, make_user, tmp_path, monkeypatch):
    monkeypatch.setenv("AGORA_TA_PACKAGE_DIR", str(tmp_path / "packages"))
    monkeypatch.setenv("AGORA_TA_DATA_DIR", str(tmp_path / "data"))
    req, owner = make_user("Req"), make_user("Owner")
    g = create_group(db, "Hospital lab", owner.id)
    db.commit()
    d = tmp_path / "data" / g.id / "heldout-2025"
    d.mkdir(parents=True)
    (d / "heldout.csv").write_text(DATA)
    runner.set_runner(runner.ContainerRunner(timeout_s=60))
    yield {"req": req, "owner": owner, "g": g, "tmp": tmp_path}
    runner.set_runner(None)
    provider.set_provider(None)


def _fake_ground(tmp_path, job=host_exec_job):
    fake = FakeDockerClient(job=job)
    prov = ContainerGroundProvider(fake, NgSettings(work_dir=str(tmp_path / "ng")))
    provider.set_provider(prov)
    return fake, prov


def _submit(client, w, archive: bytes, upload: bool = True) -> str:
    sha = hashlib.sha256(archive).hexdigest()
    r = client.post("/v1/travelinganalysis/packages", json={"owner_group_id": w["g"].id, "title": "AUC by site",
                                                            "data_ref": "heldout-2025", "code_sha256": sha,
                                                            "manifest": MANIFEST}, headers=auth(w["req"]))
    pid = r.json()["package_id"]
    if upload:
        bad = client.post(f"/v1/travelinganalysis/packages/{pid}/archive", content=archive + b"x",
                          headers=auth(w["req"]))
        assert bad.status_code == 400  # not the sealed bytes
        assert client.post(f"/v1/travelinganalysis/packages/{pid}/archive", content=archive,
                           headers=auth(w["owner"])).status_code == 403
        ok = client.post(f"/v1/travelinganalysis/packages/{pid}/archive", content=archive, headers=auth(w["req"]))
        assert ok.status_code == 200, ok.text
    client.post(f"/v1/travelinganalysis/packages/{pid}/review", json={"approve": True, "min_count": 5},
                headers=auth(w["owner"]))
    return pid


def test_package_runs_in_a_locked_container_and_is_released_by_the_owner(client, db, world):
    fake, prov = _fake_ground(world["tmp"])
    pid = _submit(client, world, tgz({"pkg/score.py": SCORE}))
    res = client.post(f"/v1/travelinganalysis/packages/{pid}/run", headers=auth(world["owner"])).json()
    assert res["status"] == "pending" and res["rows"] == [["north", 15, 0.8], ["south", None, None]]
    assert api.released_result(db, pid) is None
    ev = service.results_of(db, service.get_package(db, pid))[0].run_evidence
    assert ev["runner"] == "container" and ev["data_files"] == 1 and ev["ground_destroyed"]
    spec = fake.started[0]
    assert "--network" in spec.args() and all(m.read_only for m in spec.mounts)
    assert not fake.running and not any(Path(prov.settings.work_dir).iterdir())
    client.post(f"/v1/travelinganalysis/results/{res['result_id']}/decide", json={"release": True},
                headers=auth(world["owner"]))
    assert api.released_result(db, pid)["rows"][0] == ["north", 15, 0.8]


def test_missing_archive_or_unknown_dataset_blocks(client, db, world):
    _fake_ground(world["tmp"])
    pid = _submit(client, world, tgz({"pkg/score.py": SCORE}), upload=False)
    res = client.post(f"/v1/travelinganalysis/packages/{pid}/run", headers=auth(world["owner"])).json()
    assert res["status"] == "blocked" and res["rows"] is None
    ev = service.results_of(db, service.get_package(db, pid))[0].run_evidence
    assert "not been uploaded" in ev["error"]
    with pytest.raises(store.StoreError):
        store.load_dataset(world["g"].id, "../other-group")


def test_raw_data_dump_is_blocked_by_the_schema(client, db, world):
    _fake_ground(world["tmp"])
    pid = _submit(client, world, tgz({"pkg/score.py": NOISY}))
    res = client.post(f"/v1/travelinganalysis/packages/{pid}/run", headers=auth(world["owner"])).json()
    assert res["status"] == "blocked" and res["rows"] is None


def test_unsafe_archive_is_refused(client, db, world):
    _fake_ground(world["tmp"])
    pid = _submit(client, world, tgz({"pkg/score.py": SCORE, "../escape.py": b"x"}))
    res = client.post(f"/v1/travelinganalysis/packages/{pid}/run", headers=auth(world["owner"])).json()
    assert res["status"] == "blocked"
    assert "unsafe" in service.results_of(db, service.get_package(db, pid))[0].run_evidence["error"]


@live
def test_live_package_in_a_real_container(client, db, world):
    prov = live_provider(world["tmp"])
    provider.set_provider(prov)
    pid = _submit(client, world, tgz({"pkg/score.py": SCORE}))
    res = client.post(f"/v1/travelinganalysis/packages/{pid}/run", headers=auth(world["owner"])).json()
    assert res["status"] == "pending" and res["rows"] == [["north", 15, 0.8], ["south", None, None]]
    ev = service.results_of(db, service.get_package(db, pid))[0].run_evidence
    assert ev["network"] == "none" and ev["status"] == "succeeded"


NET_PROBE = b"""import json, socket
def tries(fn):
    try:
        fn()
        return "ok"
    except OSError as e:
        return "blocked"
r = tries(lambda: socket.create_connection(("1.1.1.1", 53), timeout=3).close())
w = tries(lambda: open("/in/b/heldout.csv", "a").write("x"))
print(json.dumps({"columns": ["site", "n", "auc"], "rows": [[r + "/" + w, 20, 0.5]]}))
"""


@live
def test_live_package_has_no_network_and_read_only_data(client, db, world):
    provider.set_provider(live_provider(world["tmp"]))
    pid = _submit(client, world, tgz({"pkg/score.py": NET_PROBE}))
    res = client.post(f"/v1/travelinganalysis/packages/{pid}/run", headers=auth(world["owner"])).json()
    assert res["rows"] == [["blocked/blocked", 20, 0.5]]


def _record_switch(monkeypatch, on: bool) -> list:
    import sys
    import types

    seen: list = []

    def switch_on(db_, name):
        seen.append((db_, name))
        return on and name == "execution"

    tw = types.SimpleNamespace(switch_on=switch_on)
    monkeypatch.setitem(sys.modules, "agora.modules.tripwire.api", tw)
    monkeypatch.setitem(sys.modules, "agora.modules.tripwire", types.SimpleNamespace(api=tw))
    return seen


def test_kill_switch_check_uses_the_callers_session(client, db, world, monkeypatch):
    _fake_ground(world["tmp"])
    pid = _submit(client, world, tgz({"pkg/score.py": SCORE}))
    seen = _record_switch(monkeypatch, on=False)
    assert service.run(db, pid, world["owner"].id).status == "pending"
    assert seen and all(s is db for s, _ in seen)


def test_execution_kill_switch_refuses_the_run(client, db, world, monkeypatch):
    from fastapi import HTTPException

    fake, _prov = _fake_ground(world["tmp"])
    pid = _submit(client, world, tgz({"pkg/score.py": SCORE}))
    _record_switch(monkeypatch, on=True)
    with pytest.raises(HTTPException) as e:
        service.run(db, pid, world["owner"].id)
    assert e.value.status_code == 503 and not fake.started
    assert service.get_package(db, pid).status == "approved"
