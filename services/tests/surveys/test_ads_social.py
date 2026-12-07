from agora.core import groups as cg
from tests.conftest import auth
from tests.surveys.test_surveys import _draft, _fund, _old, _opt_in


def _ad(client, db, make_user):
    owner = _old(make_user, "brand")
    sid = _draft(client, owner, sponsored=True, sponsor_name="Acme Pipettes")
    _fund(db, owner.id)
    r = client.post(f"/v1/surveys/{sid}/publish", headers=auth(owner))
    assert r.status_code == 200 and r.json()["status"] == "in_review", r.text
    return owner, sid


def test_ad_needs_sponsor_name(client, db, make_user):
    owner = _old(make_user, "brand")
    sid = _draft(client, owner, sponsored=True)
    _fund(db, owner.id)
    assert client.post(f"/v1/surveys/{sid}/publish", headers=auth(owner)).status_code == 400


def test_ad_review_approve_goes_live_with_sponsored_label(client, db, make_user):
    _owner, sid = _ad(client, db, make_user)
    member = _old(make_user, "m")
    _opt_in(client, member)
    assert client.get("/v1/surveys/available", headers=auth(member)).json() == []  # not live before review
    mod = _old(make_user, "mod")
    assert client.get("/v1/surveys/review/queue", headers=auth(member)).status_code == 403
    queue = client.get("/v1/surveys/review/queue", headers=auth(mod, "moderator")).json()
    assert [q["id"] for q in queue] == [sid]
    r = client.post(f"/v1/surveys/{sid}/review", json={"decision": "approve"}, headers=auth(mod, "moderator"))
    assert r.json()["status"] == "live"
    items = client.get("/v1/surveys/available", headers=auth(member)).json()
    assert items[0]["label"] == "Sponsored" and items[0]["by"] == "Acme Pipettes"
    # Members can hide sponsored surveys.
    client.put("/v1/surveys/prefs", json={"show_sponsored": False}, headers=auth(member))
    assert client.get("/v1/surveys/available", headers=auth(member)).json() == []


def test_ad_reject_only_for_allowed_reasons_and_refunds(client, db, make_user):
    from agora.modules.payments import api as pay
    owner, sid = _ad(client, db, make_user)
    mod = _old(make_user, "mod")
    h = auth(mod, "moderator")
    r = client.post(f"/v1/surveys/{sid}/review", json={"decision": "reject", "reason": "offensive",
                                                       "note": "I dislike this opinion"}, headers=h)
    assert r.status_code == 400  # disagreement is not a reason under the free-speech policy
    r = client.post(f"/v1/surveys/{sid}/review", json={"decision": "reject", "reason": "incites_violence",
                                                       "note": "Question 2 calls for attacking a named lab"}, headers=h)
    assert r.status_code == 200 and r.json()["status"] == "rejected"
    w = pay.get_or_create_wallet(db, "user", owner.id, "CAD")
    assert w["balance_minor"] == 500  # refunded


def test_likes_dislikes_and_comments(client, db, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_SURVEYS_PRICE_MINOR", "0")
    owner = _old(make_user, "owner")
    sid = _draft(client, owner)
    client.post(f"/v1/surveys/{sid}/publish", headers=auth(owner))
    a, b = _old(make_user, "Alice Realname"), _old(make_user, "Bob Realname")
    outsider = _old(make_user, "out")  # not opted in: cannot see it
    for u in (a, b):
        _opt_in(client, u)
    assert client.post(f"/v1/surveys/{sid}/reaction", json={"value": "like"}, headers=auth(a)).json()["likes"] == 1
    r = client.post(f"/v1/surveys/{sid}/reaction", json={"value": "dislike"}, headers=auth(b)).json()
    assert (r["likes"], r["dislikes"]) == (1, 1)
    r = client.post(f"/v1/surveys/{sid}/reaction", json={"value": "dislike"}, headers=auth(a)).json()
    assert (r["likes"], r["dislikes"]) == (0, 2)
    assert client.post(f"/v1/surveys/{sid}/reaction", json={"value": "like"}, headers=auth(outsider)).status_code == 404

    c = client.post(f"/v1/surveys/{sid}/comments", json={"text": "Question 3 is leading."}, headers=auth(a))
    assert c.status_code == 201, c.text
    listed = client.get(f"/v1/surveys/{sid}/comments", headers=auth(owner)).json()
    assert listed[0]["text"] == "Question 3 is leading." and a.display_name not in str(listed)
    cid = c.json()["id"]
    # The survey owner cannot delete a critic's comment; a moderator or the author can.
    assert client.delete(f"/v1/surveys/comments/{cid}", headers=auth(owner)).status_code == 403
    assert client.delete(f"/v1/surveys/comments/{cid}", headers=auth(a)).json()["status"] == "deleted"
    assert client.get(f"/v1/surveys/{sid}/comments", headers=auth(owner)).json() == []


def test_group_poll_comments_hidden_from_outsiders(client, db, make_user):
    admin = make_user("admin")
    gid = cg.create_group(db, "Lab", admin.id).id
    m = make_user("m")
    cg.add_member(db, gid, m.id)
    outsider = make_user("out")
    db.commit()
    sid = client.post("/v1/surveys", json={"audience": "group", "group_id": gid, "title": "Lunch?",
                                           "questions": [{"type": "single", "text": "Pizza?", "options": ["y", "n"]}]},
                      headers=auth(admin)).json()["id"]
    client.post(f"/v1/surveys/{sid}/publish", headers=auth(admin))
    assert client.post(f"/v1/surveys/{sid}/comments", json={"text": "yes please"}, headers=auth(m)).status_code == 201
    assert client.get(f"/v1/surveys/{sid}/comments", headers=auth(outsider)).status_code == 404
