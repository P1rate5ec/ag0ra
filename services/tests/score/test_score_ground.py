"""Score with the real GroundScorer: the scoring entrypoint runs through neutralground.api.run_job, the sheet is
validated inside the container, held as a 2-of-2 export, and read back and re-validated after both signatures."""
import hashlib
import json

import pytest

from agora.core.groups import create_group
from agora.modules.neutralground import provider
from agora.modules.neutralground.config import NgSettings
from agora.modules.neutralground.container import ContainerGroundProvider
from agora.modules.neutralground.docker_client import FakeDockerClient
from agora.modules.neutralground.models import GroundRun
from agora.modules.score import ground_job, scorer, sheet
from tests.conftest import auth
from tests.ngapps_support import host_exec_job, live, live_provider

SCHEMA = {"fields": [{"name": "accuracy", "min": 0, "max": 1, "decimals": 2},
                     {"name": "n", "min": 0, "max": 100000, "decimals": 0}]}
SCORE_PY = b"""import csv, json, os, sys
rows = list(csv.DictReader(open(os.path.join(sys.argv[1], "test.csv"))))
hits = sum(1 for r in rows if (float(r["x"]) > 0.5) == (r["y"] == "1"))
print(json.dumps({"accuracy": hits / len(rows), "n": len(rows)}))
"""
LEAKY_PY = b"""import os, sys
open('/out/rows.txt', 'w').write(open(os.path.join(sys.argv[1], 'test.csv')).read()) if os.path.isdir('/out') else None
print('{"accuracy": 0.5, "n": 3, "leak": "x,y"}')
"""
DATA = b"x,y\n0.9,1\n0.2,0\n0.7,0\n"


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


@pytest.fixture(autouse=True)
def _reset():
    yield
    scorer.set_scorer(None)
    provider.set_provider(None)


def test_job_source_fits_the_argv_cap_and_matches_sheet_rules():
    assert len(scorer.JOB_SOURCE) < 4096 and "def main" in scorer.JOB_SOURCE
    for raw in ({"accuracy": 0.91349, "n": 3}, {"accuracy": 1, "n": 2.6}):
        assert ground_job.validate(SCHEMA, raw) == sheet.validate_sheet(SCHEMA, raw)
    for bad in ({"accuracy": 2, "n": 1}, {"accuracy": "0.5", "n": 1}, {"accuracy": 0.5}, {"accuracy": True, "n": 1}):
        with pytest.raises(ValueError):
            ground_job.validate(SCHEMA, bad)
        with pytest.raises(ValueError):
            sheet.validate_sheet(SCHEMA, bad)


def test_scorer_selection(monkeypatch):
    monkeypatch.delenv("AGORA_SCORE_SCORER", raising=False)
    monkeypatch.setenv("AGORA_NEUTRALGROUND_PROVIDER", "container")
    scorer.set_scorer(None)
    assert isinstance(scorer.get_scorer(), scorer.GroundScorer)
    monkeypatch.setenv("AGORA_NEUTRALGROUND_PROVIDER", "fake")
    scorer.set_scorer(None)
    assert isinstance(scorer.get_scorer(), scorer.FakeScorer)


def _flow(client, db, make_user, code: bytes):
    ma, da = make_user("ModelAdmin"), make_user("DataAdmin")
    gm, gd = create_group(db, "ModelCo", ma.id), create_group(db, "DataLab", da.id)
    db.commit()
    pid = client.post("/v1/score/proposals", json={"model_group_id": gm.id, "data_group_id": gd.id, "title": "Eval",
                                                   "metrics": ["accuracy"], "sheet_schema": SCHEMA},
                      headers=auth(ma)).json()["id"]
    client.post(f"/v1/score/proposals/{pid}/approve", headers=auth(ma))
    assert client.post(f"/v1/score/proposals/{pid}/approve", headers=auth(da)).json()["status"] == "open"
    for u, g, name, body in ((ma, gm, "score.py", code), (da, gd, "test.csv", DATA)):
        r = client.post(f"/v1/score/proposals/{pid}/manifest", json={"group_id": g.id, "items": [
            {"name": name, "sha256": sha(body)}]}, headers=auth(u))
        assert r.status_code == 200, r.text
        r = client.post(f"/v1/score/proposals/{pid}/inputs", params={"group_id": g.id, "name": name}, content=body,
                        headers=auth(u))
        assert r.status_code == 200, r.text
    return pid, ma, da


def _ground(tmp_path, job=host_exec_job):
    fake = FakeDockerClient(job=job)
    prov = ContainerGroundProvider(fake, NgSettings(work_dir=str(tmp_path / "ng")))
    provider.set_provider(prov)
    scorer.set_scorer(scorer.GroundScorer(entrypoint="score.py", timeout_s=60))
    return fake, prov


def _sign_both(client, pid, ma, da):
    r = client.post(f"/v1/score/proposals/{pid}/run", headers=auth(ma))
    assert r.status_code == 200, r.text
    scored = r.json()
    assert scored["status"] == "scored" and scored["sheet"] is None and scored["sheet_sha256"]
    client.post(f"/v1/score/proposals/{pid}/sign", headers=auth(ma))
    return scored, client.post(f"/v1/score/proposals/{pid}/sign", headers=auth(da)).json()


def test_benchmark_runs_in_the_container_and_releases_after_both_sign(client, db, make_user, tmp_path):
    fake, _prov = _ground(tmp_path)
    pid, ma, da = _flow(client, db, make_user, SCORE_PY)
    scored, done = _sign_both(client, pid, ma, da)
    assert done["status"] == "wiped" and done["released"] and done["sheet"] == {"accuracy": 0.67, "n": 3}
    assert done["sheet_sha256"] == sheet.sha256({"accuracy": 0.67, "n": 3}) == scored["sheet_sha256"]
    run = db.query(GroundRun).one()
    assert run.status == "succeeded" and [o["name"] for o in run.outputs] == ["sheet.json"]
    args = fake.started[0].args()
    assert args[args.index("--network") + 1] == "none" and not fake.running


def test_leaky_sheet_is_refused_inside_the_ground(client, db, make_user, tmp_path):
    _ground(tmp_path)
    pid, ma, _da = _flow(client, db, make_user, LEAKY_PY)
    r = client.post(f"/v1/score/proposals/{pid}/run", headers=auth(ma))
    assert r.status_code == 409 and "schema" in r.text
    assert client.get(f"/v1/score/proposals/{pid}", headers=auth(ma)).json()["status"] == "open"


def test_extra_outputs_are_refused(client, db, make_user, tmp_path):
    _ground(tmp_path, job=lambda spec, argv: (0, {"sheet.json": b'{"accuracy":0.5,"n":3}', "x.txt": b"rows"}))
    pid, ma, _da = _flow(client, db, make_user, SCORE_PY)
    r = client.post(f"/v1/score/proposals/{pid}/run", headers=auth(ma))
    assert r.status_code == 409 and "exactly sheet.json" in r.text


@live
def test_live_benchmark_in_a_real_container(client, db, make_user, tmp_path):
    prov = live_provider(tmp_path)
    provider.set_provider(prov)
    scorer.set_scorer(scorer.GroundScorer(entrypoint="score.py", timeout_s=60))
    pid, ma, da = _flow(client, db, make_user, SCORE_PY)
    _scored, done = _sign_both(client, pid, ma, da)
    assert done["sheet"] == {"accuracy": 0.67, "n": 3} and done["status"] == "wiped"
    run = db.query(GroundRun).one()
    assert run.info["limits"]["network"] == "none" and run.info["container"].startswith("agora-ngapps-")
    assert json.loads(json.dumps(run.outputs))[0]["name"] == "sheet.json"


@live
def test_live_leaky_entrypoint_gets_nothing_out(client, db, make_user, tmp_path):
    provider.set_provider(live_provider(tmp_path))
    scorer.set_scorer(scorer.GroundScorer(entrypoint="score.py", timeout_s=60))
    pid, ma, _da = _flow(client, db, make_user, LEAKY_PY)
    r = client.post(f"/v1/score/proposals/{pid}/run", headers=auth(ma))
    assert r.status_code == 409 and "schema" in r.text
