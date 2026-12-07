"""Look Then Pay end to end with the sealed check on Neutral Ground's container provider (fake Docker client
executing the fixed check script on the host; real Docker in the live test). Escrow stays on its fakes."""
import base64
import hashlib
import json
from pathlib import Path

import pytest

from agora.modules.escrow import api as escrow
from agora.modules.escrow import compliance, providers
from agora.modules.lookthenpay import check_job, checker, service
from agora.modules.lookthenpay.sealed import SealedGround
from agora.modules.neutralground import provider
from agora.modules.neutralground.config import NgSettings
from agora.modules.neutralground.container import ContainerGroundProvider
from agora.modules.neutralground.docker_client import FakeDockerClient
from agora.modules.seal import api as seal
from tests.conftest import auth
from tests.ngapps_support import host_exec_job, live, live_provider

ARTIFACT = ("age,dx,site\n" + "41,E11,north\n" * 1200).encode()
SHA = hashlib.sha256(ARTIFACT).hexdigest()
KEY = base64.b64encode(b"k" * 32).decode()
ASSERTIONS = [{"id": "rows", "kind": "row_count_at_least", "params": {"min": 1000}},
              {"id": "cols", "kind": "columns_include", "params": {"columns": ["age", "dx"]}},
              {"id": "hash", "kind": "sha256_equals", "params": {"sha256": SHA}},
              {"id": "fmt", "kind": "format_is", "params": {"format": "csv"}}]


@pytest.fixture(autouse=True)
def _fresh(monkeypatch, tmp_path):
    providers.set_providers()
    compliance.set_config()
    monkeypatch.setenv("AGORA_FLAG_LOOKTHENPAY", "1")
    monkeypatch.setenv("AGORA_LTP_HELD_DIR", str(tmp_path / "held"))
    checker.set_backends(ground=SealedGround(timeout_s=60))
    yield
    providers.set_providers()
    checker.set_backends()
    provider.set_provider(None)


def _fake_ground(tmp_path, job=host_exec_job):
    fake = FakeDockerClient(job=job)
    provider.set_provider(ContainerGroundProvider(fake, NgSettings(work_dir=str(tmp_path / "ng"))))
    return fake


def _deposited(client, db, make_user, assertions=ASSERTIONS, artifact=ARTIFACT):
    seller, buyer = make_user("Seller"), make_user("Buyer")
    db.commit()
    lid = client.post("/v1/lookthenpay/listings", json={"title": "Cohort", "assertions": assertions,
                                                        "artifact_sha256": SHA, "price_minor": 50_000},
                      headers=auth(seller)).json()["id"]
    pid = client.post(f"/v1/lookthenpay/listings/{lid}/purchase", headers=auth(buyer)).json()["id"]
    r = client.post(f"/v1/lookthenpay/purchases/{pid}/deposit", json={"key_b64": KEY}, headers=auth(seller))
    assert r.status_code == 200, r.text
    assert client.post(f"/v1/lookthenpay/purchases/{pid}/artifact", content=ARTIFACT + b"!",
                       headers=auth(seller)).status_code == 400  # not the listed bytes
    assert client.post(f"/v1/lookthenpay/purchases/{pid}/artifact", content=ARTIFACT,
                       headers=auth(buyer)).status_code == 403
    if artifact is not None:
        r = client.post(f"/v1/lookthenpay/purchases/{pid}/artifact", content=artifact, headers=auth(seller))
        assert r.status_code == 200, r.text
    service.fund(db, pid, buyer.id)
    p = service.get_purchase(db, pid)
    escrow.mark_funded(db, p.deal_id)
    db.commit()
    return pid, seller, buyer


def test_check_script_matches_the_fake_checker():
    facts = check_job.measure(ARTIFACT)
    assert facts["rows"] == 1200 and facts["format"] == "csv"
    assert check_job.evaluate(ASSERTIONS, facts) == checker.FakeChecker().evaluate(ASSERTIONS, facts)
    js = json.dumps({"rows": [{"a": 1}], "metrics": {"auc": 0.9}}).encode()
    assert check_job.evaluate([{"id": "m", "kind": "metric_at_least", "params": {"metric": "auc", "min": 0.8}}],
                              check_job.measure(js)) == {"m": True}


def test_sealed_check_passes_and_exchanges(client, db, make_user, tmp_path):
    fake = _fake_ground(tmp_path)
    pid, _seller, buyer = _deposited(client, db, make_user)
    r = client.post(f"/v1/lookthenpay/purchases/{pid}/check", headers=auth(buyer))
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["state"] == "exchanged" and out["results"] == {"rows": True, "cols": True, "hash": True, "fmt": True}
    p = service.get_purchase(db, pid)
    assert seal.is_released(db, p.key_seal_id)
    assert escrow.deal_status(db, p.deal_id)["milestones"][0]["state"] == "released"
    cmd = fake.execs[0][1]
    assert cmd[:3] == ["python", "-I", "-c"] and "/in/a/artifact" in cmd
    args = fake.started[0].args()
    assert args[args.index("--network") + 1] == "none" and not fake.running
    assert client.get(f"/v1/lookthenpay/purchases/{pid}/key", headers=auth(buyer)).json()["key_b64"] == KEY


def test_sealed_check_fails_refunds_and_wipes(client, db, make_user, tmp_path):
    _fake_ground(tmp_path)
    strict = [*ASSERTIONS, {"id": "more", "kind": "row_count_at_least", "params": {"min": 5000}}]
    pid, _seller, buyer = _deposited(client, db, make_user, assertions=strict)
    out = client.post(f"/v1/lookthenpay/purchases/{pid}/check", headers=auth(buyer)).json()
    assert out["state"] == "refunded" and out["results"]["more"] is False and out["results"]["rows"] is True
    p = service.get_purchase(db, pid)
    assert not Path(tmp_path / "held" / p.ground_session_id).exists()
    assert not seal.is_released(db, p.key_seal_id)


def test_tampered_output_counts_as_fail(client, db, make_user, tmp_path):
    _fake_ground(tmp_path, job=lambda spec, argv: (0, {"results.json": b'{"rows": true, "cols": true, '
                                                       b'"hash": true, "fmt": true}', "rows.csv": b"leak"}))
    pid, _seller, buyer = _deposited(client, db, make_user)
    out = client.post(f"/v1/lookthenpay/purchases/{pid}/check", headers=auth(buyer)).json()
    assert out["state"] == "refunded" and not any(out["results"].values())


def test_check_without_artifact_is_refused(client, db, make_user, tmp_path):
    _fake_ground(tmp_path)
    pid, _seller, buyer = _deposited(client, db, make_user, artifact=None)
    r = client.post(f"/v1/lookthenpay/purchases/{pid}/check", headers=auth(buyer))
    assert r.status_code == 409 and service.get_purchase(db, pid).state == "deposited"


@live
def test_live_sealed_check(client, db, make_user, tmp_path):
    provider.set_provider(live_provider(tmp_path))
    pid, _seller, buyer = _deposited(client, db, make_user)
    out = client.post(f"/v1/lookthenpay/purchases/{pid}/check", headers=auth(buyer)).json()
    assert out["state"] == "exchanged" and all(out["results"].values())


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


def test_kill_switch_check_uses_the_callers_session(client, db, make_user, tmp_path, monkeypatch):
    _fake_ground(tmp_path)
    pid, _seller, buyer = _deposited(client, db, make_user)
    seen = _record_switch(monkeypatch, on=False)
    assert service.run_check(db, pid, buyer.id).state == "exchanged"
    assert seen and all(s is db for s, _ in seen)


def test_execution_kill_switch_refuses_the_check(client, db, make_user, tmp_path, monkeypatch):
    from fastapi import HTTPException

    fake = _fake_ground(tmp_path)
    pid, _seller, buyer = _deposited(client, db, make_user)
    _record_switch(monkeypatch, on=True)
    with pytest.raises(HTTPException) as e:
        service.run_check(db, pid, buyer.id)
    assert e.value.status_code == 503 and not fake.started
    assert service.get_purchase(db, pid).state == "deposited"
