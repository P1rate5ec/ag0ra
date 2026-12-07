from datetime import timedelta

import pytest
from fastapi import HTTPException

from agora.core.groups import create_group
from agora.core.ids import utcnow
from agora.modules.neutralground import api, provider
from agora.modules.neutralground.models import GroundSession
from agora.modules.seal import api as seal_api
from tests.conftest import auth

H1 = "a" * 64
H2 = "b" * 64
H3 = "c" * 64


@pytest.fixture
def world(db, make_user):
    provider.set_provider(provider.FakeGroundProvider())
    a_admin, a_member, b_admin, outsider = make_user("A admin"), make_user("A m"), make_user("B admin"), make_user("X")
    ga = create_group(db, "Lab A", a_admin.id, [a_member.id])
    gb = create_group(db, "Lab B", b_admin.id)
    db.commit()
    yield {"a_admin": a_admin, "a_member": a_member, "b_admin": b_admin, "outsider": outsider, "ga": ga, "gb": gb}
    provider.set_provider(None)


def _open(db, w):
    s = api.open_session(db, w["ga"].id, w["gb"].id, w["a_admin"].id, "merge cohorts", {"k": 1})
    return api.accept_session(db, s["session_id"], w["b_admin"].id)


def test_full_lifecycle(db, world):
    w = world
    s = api.open_session(db, w["ga"].id, w["gb"].id, w["a_admin"].id, "merge cohorts")
    assert s["status"] == "proposed"
    with pytest.raises(HTTPException) as e:
        api.accept_session(db, s["session_id"], w["a_admin"].id)
    assert e.value.status_code == 403
    s = api.accept_session(db, s["session_id"], w["b_admin"].id)
    assert s["status"] == "open" and s["expires_at"] and s["attested"] is False
    sid = s["session_id"]

    view_a = api.submit_manifest(db, sid, w["ga"].id, w["a_member"].id, [{"name": "cohortA.csv", "sha256": H1}])
    assert view_a["my_manifest"][0]["seal_id"]
    view_b = api.submit_manifest(db, sid, w["gb"].id, w["b_admin"].id, [{"name": "secret-b.parquet", "sha256": H2}])
    # neither side sees the other's names or hashes
    assert [i["name"] for i in view_b["my_manifest"]] == ["secret-b.parquet"]
    status = api.session_status(db, sid)
    assert "cohortA.csv" not in str(status) and H1 not in str(status)
    assert status["manifest_counts"] == {w["ga"].id: 1, w["gb"].id: 1}

    ex = api.request_export(db, sid, w["a_member"].id, "merged-stats.csv", H3, "aggregate table")
    assert ex["status"] == "pending"
    with pytest.raises(HTTPException) as e:  # members are not admins
        api.sign_export(db, ex["export_id"], w["a_member"].id)
    assert e.value.status_code == 403
    ex = api.sign_export(db, ex["export_id"], w["a_admin"].id)
    assert ex["status"] == "pending" and ex["signed_by_groups"] == [w["ga"].id]
    with pytest.raises(HTTPException):
        api.sign_export(db, ex["export_id"], w["a_admin"].id)
    ex = api.sign_export(db, ex["export_id"], w["b_admin"].id)
    assert ex["status"] == "released" and seal_api.verify_hash(db, ex["seal_id"], H3)
    assert api.export_is_released(db, ex["export_id"])

    pending = api.request_export(db, sid, w["b_admin"].id, "raw.csv", H2, "should never leave")
    wiped = api.wipe(db, sid, w["b_admin"].id)
    assert wiped["status"] == "wiped" and wiped["wipe_seal_id"]
    assert seal_api.get_seal(db, wiped["wipe_seal_id"])["kind"] == "neutralground.wipe"
    assert next(e for e in wiped["exports"] if e["export_id"] == pending["export_id"])["status"] == "voided"
    ref = db.get(GroundSession, sid).provider_ref
    assert provider.get_provider().grounds[ref]["alive"] is False  # type: ignore[attr-defined]
    with pytest.raises(HTTPException) as e:
        api.submit_manifest(db, sid, w["ga"].id, w["a_admin"].id, [{"name": "late", "sha256": H1}])
    assert e.value.status_code == 409


def test_rules(db, world):
    w = world
    with pytest.raises(HTTPException):  # only admins of A may open
        api.open_session(db, w["ga"].id, w["gb"].id, w["a_member"].id, "x")
    with pytest.raises(HTTPException):
        api.open_session(db, w["ga"].id, w["ga"].id, w["a_admin"].id, "x")
    s = _open(db, w)
    sid = s["session_id"]
    with pytest.raises(HTTPException) as e:  # cannot load for the other group
        api.submit_manifest(db, sid, w["gb"].id, w["a_admin"].id, [{"name": "n", "sha256": H1}])
    assert e.value.status_code == 403
    with pytest.raises(HTTPException) as e:  # outsiders get 404
        api.request_export(db, sid, w["outsider"].id, "n", H1, "")
    assert e.value.status_code == 404
    with pytest.raises(HTTPException):
        api.submit_manifest(db, sid, w["ga"].id, w["a_admin"].id, [{"name": "n", "sha256": "zz"}])


def test_expiry_wipes(db, world):
    w = world
    s = _open(db, w)
    row = db.get(GroundSession, s["session_id"])
    row.expires_at = utcnow() - timedelta(minutes=1)
    db.flush()
    assert api.expire_due(db) == 1
    st = api.session_status(db, s["session_id"])
    assert st["status"] == "wiped" and st["wipe_reason"] == "expired"


def test_provision_failure(db, world):
    w = world
    provider.set_provider(provider.FakeGroundProvider(fail_provision=True))
    s = api.open_session(db, w["ga"].id, w["gb"].id, w["a_admin"].id, "x")
    s = api.accept_session(db, s["session_id"], w["b_admin"].id)
    assert s["status"] == "failed"


def test_routes(client, db, world):
    w = world
    r = client.post("/v1/neutralground/sessions", headers=auth(w["a_admin"]),
                    json={"group_a_id": w["ga"].id, "group_b_id": w["gb"].id, "purpose": "p"})
    assert r.status_code == 200, r.text
    sid = r.json()["session_id"]
    assert client.get(f"/v1/neutralground/sessions/{sid}", headers=auth(w["outsider"])).status_code == 404
    assert client.post(f"/v1/neutralground/sessions/{sid}/accept", headers=auth(w["b_admin"])).json()["status"] == "open"
    r = client.post(f"/v1/neutralground/sessions/{sid}/manifest", headers=auth(w["a_admin"]),
                    json={"group_id": w["ga"].id, "items": [{"name": "a.csv", "sha256": H1}]})
    assert r.status_code == 200
    rb = client.get(f"/v1/neutralground/sessions/{sid}", headers=auth(w["b_admin"])).json()
    assert rb["my_manifest"] == [] and "a.csv" not in str(rb)
    ex = client.post(f"/v1/neutralground/sessions/{sid}/exports", headers=auth(w["b_admin"]),
                     json={"artifact_name": "out", "sha256": H3}).json()
    for u in (w["a_admin"], w["b_admin"]):
        r = client.post(f"/v1/neutralground/exports/{ex['export_id']}/sign", headers=auth(u))
        assert r.status_code == 200
    assert r.json()["status"] == "released"
    log = client.get(f"/v1/neutralground/sessions/{sid}/audit", headers=auth(w["b_admin"])).json()
    assert [a["action"] for a in log][:3] == ["proposed", "accepted", "provisioned"]
    assert "a.csv" not in str(log)
    assert client.get(f"/v1/neutralground/sessions/{sid}/audit", headers=auth(w["outsider"])).status_code == 404
    assert client.post(f"/v1/neutralground/sessions/{sid}/wipe", headers=auth(w["a_admin"])).json()["status"] == "wiped"
