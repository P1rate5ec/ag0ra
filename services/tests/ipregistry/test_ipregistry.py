import hashlib

import pytest

from agora.core import events
from agora.core.groups import create_group
from agora.modules.ipregistry import api
from tests.conftest import auth

H = hashlib.sha256(b"dataset v1").hexdigest()


def test_register_seals_and_states_not_a_patent(db, make_user):
    u = make_user()
    r = api.register(db, u.id, "dataset", "Cell atlas v1", H, "CC-BY",
                     [{"user_id": u.id, "name": "A", "roles": ["Data curation"]}], {"description": "d"})
    assert r["license"] == "CC-BY-4.0" and r["seal_id"]
    assert "not a patent" in r["statement"]
    assert r["timestamp"]["methods"]["local_chain"] == "complete"
    from agora.modules.seal import api as seal_api

    assert seal_api.verify_payload(db, r["seal_id"], b"dataset v1")


@pytest.mark.parametrize("kwargs,err", [
    ({"kind": "poem"}, ValueError), ({"license": "GPL"}, ValueError), ({"license": "custom"}, ValueError),
    ({"sha256_hex": "nothex"}, ValueError), ({"meta": {"visibility": "group", "group_id": "g1"}}, PermissionError),
])
def test_validation(db, make_user, kwargs, err):
    u = make_user()
    args = {"kind": "code", "title": "t", "sha256_hex": H, "license": "MIT", "contributors": [], "meta": None, **kwargs}
    with pytest.raises(err):
        api.register(db, u.id, **args)


def test_custom_license_ok(db, make_user):
    u = make_user()
    r = api.register(db, u.id, "result", "t", H, "custom", [], {"license_text": "Ask me first."})
    assert r["license_text"] == "Ask me first."


def test_visibility_and_export_routes(client, db, make_user, monkeypatch):
    owner, contrib, member, stranger = make_user(), make_user(), make_user(), make_user()
    g = create_group(db, "Lab", owner.id, [member.id])
    db.commit()
    from agora.modules.ledger import api as ledger_api

    monkeypatch.setattr(ledger_api, "contributions_for",
                        lambda db, kind, sid: [{"id": "c1", "user_id": contrib.id, "kind": "code", "group_id": g.id},
                                               {"id": "c2", "user_id": owner.id, "kind": "idea", "group_id": g.id}])
    body = {"kind": "code", "title": "Solver", "sha256": H, "license": "Apache-2.0", "visibility": "group",
            "group_id": g.id, "ledger_subject_id": "proj1",
            "contributors": [{"user_id": contrib.id, "name": "C", "roles": ["Software"], "ledger_contribution_ids": ["c1"]}]}
    r = client.post("/v1/ipregistry/records", json=body, headers=auth(owner))
    assert r.status_code == 200, r.text
    rec = r.json()
    assert [c["id"] for c in rec["ledger_contributions"]] == ["c1"]
    rid = rec["id"]
    assert client.get(f"/v1/ipregistry/records/{rid}", headers=auth(member)).status_code == 200
    assert client.get(f"/v1/ipregistry/records/{rid}", headers=auth(stranger)).status_code == 404
    assert client.get(f"/v1/ipregistry/groups/{g.id}", headers=auth(stranger)).status_code == 404
    assert len(client.get(f"/v1/ipregistry/groups/{g.id}", headers=auth(member)).json()["records"]) == 1
    assert client.get(f"/v1/ipregistry/records/{rid}/export", headers=auth(member)).status_code == 403
    ex = client.get(f"/v1/ipregistry/records/{rid}/export", headers=auth(contrib)).json()
    assert "not a patent" in ex["statement"] and ex["proof"]["sha256"] == H
    from agora.modules.seal.verify import verify_bundle

    assert verify_bundle(ex["proof"], content=b"dataset v1")["ok"]
    assert client.patch(f"/v1/ipregistry/records/{rid}/visibility", json={"visibility": "public"},
                        headers=auth(member)).status_code == 404
    assert client.patch(f"/v1/ipregistry/records/{rid}/visibility", json={"visibility": "public"},
                        headers=auth(owner)).json()["visibility"] == "public"
    pub = client.get("/v1/ipregistry/public", headers=auth(stranger)).json()
    assert [x["id"] for x in pub["records"]] == [rid] and "not a patent" in pub["statement"]


def test_ledger_missing_degrades(db, make_user, monkeypatch):
    from agora.modules.ledger import api as ledger_api

    def boom(*a):
        raise RuntimeError("down")

    monkeypatch.setattr(ledger_api, "contributions_for", boom)
    u = make_user()
    r = api.register(db, u.id, "idea", "t", H, "CC0", [], {"ledger_subject_id": "x"})
    from agora.modules.ipregistry.models import IPRecord
    from agora.modules.ipregistry.service import to_dict

    assert to_dict(db, db.get(IPRecord, r["id"]), include_ledger=True)["ledger_contributions"] == []


def test_export_and_delete(db, make_user):
    owner, contrib = make_user(), make_user()
    a = api.register(db, owner.id, "idea", "mine", H, "MIT", [])
    b = api.register(db, contrib.id, "idea", "theirs", H, "MIT", [{"user_id": owner.id, "name": "O", "roles": ["x"]}])
    ex = api.export_user_data(db, owner.id)
    assert [r["id"] for r in ex["records"]] == [a["id"]] and [r["id"] for r in ex["contributor_on"]] == [b["id"]]
    events.publish(db, "user.deleted", {"user_id": owner.id})
    db.flush()
    assert api.get_record(db, a["id"], contrib.id) is None
    assert api.get_record(db, b["id"], contrib.id)["contributors"][0]["name"] == "(deleted account)"
