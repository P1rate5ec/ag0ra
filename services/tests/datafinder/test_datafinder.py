from agora.core import groups as cg
from tests.conftest import auth

CARD = {"modality": "single-cell RNA-seq", "organism": "zebrafish", "size_bucket": "large",
        "conditions": ["heart regeneration", "cryoinjury"], "access_terms": "collaboration", "rights_status": "group"}


def _setup(client, db, make_user):
    holder, searcher = make_user("holder"), make_user("searcher")
    g = cg.create_group(db, "Fish Lab", holder.id, description="zebrafish heart")
    other = make_user("other")
    g2 = cg.create_group(db, "Mouse Lab", other.id)
    db.commit()
    r = client.post(f"/v1/datafinder/groups/{g.id}/cards", json=CARD, headers=auth(holder))
    assert r.status_code == 200, r.text
    client.post(f"/v1/datafinder/groups/{g2.id}/cards", json={**CARD, "modality": "MRI", "organism": "mouse",
                "conditions": ["brain"]}, headers=auth(other))
    return holder, searcher, g.id


def test_no_names_search_request_and_reveal(client, db, make_user):
    holder, searcher, gid = _setup(client, db, make_user)
    r = client.post("/v1/datafinder/search", json={"text": "zebrafish heart regeneration single-cell RNA-seq"},
                    headers=auth(searcher))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["count"] == 1
    ds = body["datasets"][0]
    assert ds["organism"] == "zebrafish" and "group_id" not in ds and "id" not in ds and "score" not in ds
    assert gid not in str(body) and "Fish Lab" not in str(body)
    # Another user cannot use my result handle.
    stranger = make_user("s")
    assert client.post(f"/v1/datafinder/hits/{ds['ref']}/request", json={}, headers=auth(stranger)).status_code == 404
    r = client.post(f"/v1/datafinder/hits/{ds['ref']}/request", json={"message": "We study fin regeneration"},
                    headers=auth(searcher))
    assert r.status_code == 200 and "group" not in r.json()
    assert client.post(f"/v1/datafinder/hits/{ds['ref']}/request", json={}, headers=auth(searcher)).status_code == 409
    inbox = client.get(f"/v1/datafinder/groups/{gid}/requests", headers=auth(holder)).json()
    assert inbox[0]["message"] == "We study fin regeneration" and inbox[0]["message_is_untrusted"]
    assert client.get(f"/v1/datafinder/groups/{gid}/requests", headers=auth(searcher)).status_code == 403
    rid = inbox[0]["id"]
    assert client.post(f"/v1/datafinder/requests/{rid}/decide", json={"reveal": True}, headers=auth(searcher)).status_code == 404
    r = client.post(f"/v1/datafinder/requests/{rid}/decide", json={"reveal": True}, headers=auth(holder))
    assert r.status_code == 200, r.text
    conv = r.json()["conversation_group_id"]
    assert cg.is_member(db, conv, searcher.id)
    mine = client.get("/v1/datafinder/requests", headers=auth(searcher)).json()[0]
    assert mine["group"]["id"] == gid
    r = client.post(f"/v1/datafinder/requests/{rid}/deal", json={"title": "Data access", "amount_minor": 5000},
                    headers=auth(holder))
    assert r.status_code == 200, r.text
    assert r.json()["deal_id"]


def test_decline_reveals_nothing_and_own_group_excluded(client, db, make_user):
    holder, searcher, gid = _setup(client, db, make_user)
    own = client.post("/v1/datafinder/search", json={"text": "zebrafish heart regeneration"}, headers=auth(holder)).json()
    assert own["count"] == 0
    ref = client.post("/v1/datafinder/search", json={"text": "zebrafish heart regeneration"},
                      headers=auth(searcher)).json()["datasets"][0]["ref"]
    client.post(f"/v1/datafinder/hits/{ref}/request", json={}, headers=auth(searcher))
    rid = client.get(f"/v1/datafinder/groups/{gid}/requests", headers=auth(holder)).json()[0]["id"]
    client.post(f"/v1/datafinder/requests/{rid}/decide", json={"reveal": False}, headers=auth(holder))
    mine = client.get("/v1/datafinder/requests", headers=auth(searcher)).json()[0]
    assert mine["status"] == "declined" and "group" not in mine
    assert client.post(f"/v1/datafinder/requests/{rid}/deal", json={"title": "x", "amount_minor": 1},
                       headers=auth(holder)).status_code == 409


def test_validation_and_rate_limit(client, db, make_user):
    holder, searcher, gid = _setup(client, db, make_user)
    bad = client.post(f"/v1/datafinder/groups/{gid}/cards", json={**CARD, "size_bucket": "huge"}, headers=auth(holder))
    assert bad.status_code == 400
    assert client.post(f"/v1/datafinder/groups/{gid}/cards", json=CARD, headers=auth(searcher)).status_code == 403
    codes = [client.post("/v1/datafinder/search", json={"text": "zebrafish"}, headers=auth(searcher)).status_code
             for _ in range(11)]
    assert codes[-1] == 429 and set(codes[:10]) == {200}
