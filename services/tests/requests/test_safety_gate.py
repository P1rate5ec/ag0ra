"""Connect requests honour contact preferences, restricts and the protective rule for younger members."""
from agora.core import groups
from agora.core.models import EventLog
from agora.modules.moderation import safety
from tests.conftest import auth
from tests.moderation.teen_helpers import chosen_group


def teen(make_user, name="Teen"):
    return make_user(name, age_checked=True, adult_confirmed=False)


def send(client, a, b):
    return client.post("/v1/requests", json={"to_user_id": b.id, "note": "hi"}, headers=auth(a))


def notified(db, user_id):
    return [e for e in db.query(EventLog).filter(EventLog.type == "notify").all() if e.payload.get("user_id") == user_id]


def test_restricted_sender_lands_in_filtered_folder_silently(client, db, make_user):
    a, b = make_user(), make_user()
    client.post(f"/v1/moderation/restricts/{b.id}", headers=auth(a))
    r = send(client, b, a)
    assert r.status_code == 201 and "folder" not in r.json()  # the sender is not told
    assert client.get("/v1/requests/incoming", headers=auth(a)).json() == []
    filt = client.get("/v1/requests/incoming?folder=filtered", headers=auth(a)).json()
    assert [x["from_user_id"] for x in filt] == [b.id] and filt[0]["folder"] == "filtered"
    assert [x["to_user_id"] for x in client.get("/v1/requests/outgoing", headers=auth(b)).json()] == [a.id]
    # the recipient can still accept from the filtered folder
    assert client.post(f"/v1/requests/{filt[0]['id']}/accept", headers=auth(a)).status_code == 200


def test_filtered_request_sends_no_notification(client, db, make_user):
    a, b, c = make_user(), make_user(), make_user()
    safety.set_contact_prefs(db, a.id, "nobody", "filter")
    db.commit()
    assert send(client, b, a).status_code == 201
    db.expire_all()
    assert not [n for n in notified(db, a.id) if n.payload.get("kind") == "connect_request"]
    assert send(client, c, b).status_code == 201  # normal inbox still notifies
    db.expire_all()
    assert client.get("/v1/requests/incoming", headers=auth(b)).json()[0]["folder"] == "inbox"


def test_refused_by_preferences(client, db, make_user):
    a, b = make_user(), make_user()
    safety.set_contact_prefs(db, a.id, "nobody", "refuse")
    db.commit()
    r = send(client, b, a)
    assert r.status_code == 403 and "isn't accepting" in r.text
    safety.set_contact_prefs(db, a.id, "groups", "refuse")
    db.commit()
    assert "share a group" in send(client, b, a).text


def test_blocked_still_refused(client, db, make_user):
    a, b = make_user(), make_user()
    client.post(f"/v1/moderation/blocks/{b.id}", headers=auth(a))
    assert send(client, b, a).status_code == 403


def test_adult_cannot_request_minor_without_shared_group(client, db, make_user):
    adult, kid = make_user("Adult"), teen(make_user)
    r = send(client, adult, kid)
    assert r.status_code == 403
    assert safety.TEEN_MESSAGE in r.text
    safety.set_contact_prefs(db, kid.id, "everyone", "filter")  # a younger member cannot widen this for adults
    db.commit()
    assert send(client, adult, kid).status_code == 403
    g = groups.create_group(db, "Lab", kid.id, [kid.id, adult.id], kind="discuss")
    db.commit()
    assert send(client, adult, kid).status_code == 403  # self-join groups do not count
    g.kind = "study"
    db.commit()
    # third-pass audit N2: a group the adult is in does not count unless the younger member chose it (teen.py)
    assert send(client, adult, kid).status_code == 403
    chosen_group(db, make_user, adult, kid)
    assert send(client, adult, kid).status_code == 201


def test_minor_default_prefs_and_minor_to_minor(client, db, make_user):
    kid, other_kid = teen(make_user, "K1"), teen(make_user, "K2")
    prefs = client.get("/v1/moderation/contact-prefs", headers=auth(kid)).json()
    assert prefs == {"allow": "groups", "outside": "filter", "limited": True}
    assert send(client, other_kid, kid).status_code == 201  # outside groups: filtered, not refused
    assert client.get("/v1/requests/incoming?folder=filtered", headers=auth(kid)).json()
    client.put("/v1/moderation/contact-prefs", json={"allow": "everyone", "outside": "filter"}, headers=auth(kid))
    third = teen(make_user, "K3")
    assert send(client, third, kid).status_code == 201
    assert client.get("/v1/requests/incoming", headers=auth(kid)).json()[0]["from_user_id"] == third.id


def test_minor_may_request_adult(client, make_user):
    adult, kid = make_user(), teen(make_user)
    assert send(client, kid, adult).status_code == 201
