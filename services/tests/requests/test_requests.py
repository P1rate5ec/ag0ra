from datetime import timedelta

from agora.core import groups
from agora.core.ids import utcnow
from agora.core.models import EventLog as Ev
from agora.modules.requests import api, intro, service
from agora.modules.requests.models import FitRating
from tests.conftest import auth


def events(db, t):
    return [e.payload for e in db.query(Ev).filter(Ev.type == t).all()]


def connect(client, a, b):
    r = client.post("/v1/requests", json={"to_user_id": b.id, "note": "hi"}, headers=auth(a))
    assert r.status_code == 201, r.text
    r2 = client.post(f"/v1/requests/{r.json()['id']}/accept", headers=auth(b))
    assert r2.status_code == 200, r2.text
    return r.json()["id"], r2.json()["interview"]


def test_flow_accept(client, db, make_user, chat):
    a, b = make_user("A"), make_user("B")
    rid, iv = connect(client, a, b)
    db.expire_all()
    assert api.are_connected(db, a.id, b.id) and api.connections_of(db, a.id) == [b.id]
    (args, _), = chat.called("open_dm")
    assert set(args[0]) == {a.zulip_user_id, b.zulip_user_id}
    assert f"/meet/interview/{iv['id']}" in args[1] and "jwt" not in args[1] and "3." in args[1]
    assert iv["jitsi_url"].endswith(f"/meet/interview/{iv['id']}")  # token-free Agora link, signed per viewer
    ev = events(db, "request.accepted")[0]
    assert ev["request_id"] == rid and ev["interview_id"] == iv["id"]
    opened = events(db, "request.intro_opened")[0]  # the DM opens after commit (outbox); the route still returns its id
    assert iv["conversation_id"] and opened["conversation_id"] == iv["conversation_id"]
    assert not api.has_pending(db, a.id, b.id)


def test_refusals(client, db, make_user, monkeypatch):
    a, b = make_user("A"), make_user("B")
    h = auth(a)
    assert client.post("/v1/requests", json={"to_user_id": a.id}, headers=h).status_code == 400
    assert client.post("/v1/requests", json={"to_user_id": b.id}, headers=h).status_code == 201
    assert client.post("/v1/requests", json={"to_user_id": b.id}, headers=h).status_code == 409
    assert client.post("/v1/requests", json={"to_user_id": a.id}, headers=auth(b)).status_code == 409
    agent = make_user("Bot", is_agent=True)
    assert client.post("/v1/requests", json={"to_user_id": b.id}, headers=auth(agent)).status_code == 403
    monkeypatch.setenv("AGORA_REQUESTS_DAILY_CAP", "1")
    c = make_user("C")
    assert client.post("/v1/requests", json={"to_user_id": c.id}, headers=h).status_code == 429


def test_blocked_and_moderated(client, make_user, monkeypatch):
    import sys
    import types

    a, b = make_user("A"), make_user("B")
    mod = types.ModuleType("agora.modules.moderation.api")
    mod.is_blocked = lambda db, x, y: True
    mod.check_text = lambda t: (False, ["bad"])
    mod.can_request = lambda db, x, y: (True, "ok")
    pkg = types.ModuleType("agora.modules.moderation")
    monkeypatch.setitem(sys.modules, "agora.modules.moderation", pkg)
    monkeypatch.setitem(sys.modules, "agora.modules.moderation.api", mod)
    assert client.post("/v1/requests", json={"to_user_id": b.id}, headers=auth(a)).status_code == 403
    mod.is_blocked = lambda db, x, y: False
    assert client.post("/v1/requests", json={"to_user_id": b.id, "note": "x"}, headers=auth(a)).status_code == 400


def test_only_recipient_and_listing(client, make_user):
    a, b, c = make_user("A"), make_user("B"), make_user("C")
    rid = client.post("/v1/requests", json={"to_user_id": b.id}, headers=auth(a)).json()["id"]
    assert [r["id"] for r in client.get("/v1/requests/incoming", headers=auth(b)).json()] == [rid]
    assert [r["id"] for r in client.get("/v1/requests/outgoing", headers=auth(a)).json()] == [rid]
    for who in (a, c):
        assert client.post(f"/v1/requests/{rid}/accept", headers=auth(who)).status_code == 404
        assert client.post(f"/v1/requests/{rid}/decline", headers=auth(who)).status_code == 404
    assert client.post(f"/v1/requests/{rid}/withdraw", headers=auth(b)).status_code == 404
    assert client.post(f"/v1/requests/{rid}/decline", headers=auth(b)).json()["status"] == "declined"
    rid2 = client.post("/v1/requests", json={"to_user_id": b.id}, headers=auth(a)).json()["id"]
    assert client.post(f"/v1/requests/{rid2}/withdraw", headers=auth(a)).json()["status"] == "withdrawn"


def test_rating_private_and_due(client, db, make_user):
    a, b, c = make_user("A"), make_user("B"), make_user("C")
    _, iv = connect(client, a, b)
    url = f"/v1/requests/interviews/{iv['id']}/rate"
    assert client.post(url, json={"good_fit": True, "note": "n"}, headers=auth(c)).status_code == 404
    r = client.post(url, json={"good_fit": True, "note": "secret"}, headers=auth(a))
    assert r.json() == {"ok": True}
    ev = events(db, "interview.rated")[0]
    assert ev == {"rater_id": a.id, "other_id": b.id, "good_fit": True}
    assert service.due_ratings(db, utcnow()) == 0
    n = service.due_ratings(db, utcnow() + timedelta(hours=25))
    assert n == 1  # only b still owes a rating
    notes = [e for e in events(db, "notify") if e["kind"] == "interview_rating_due"]
    assert [e["user_id"] for e in notes] == [b.id]
    assert db.query(FitRating).count() == 1
    assert service.due_ratings(db, utcnow() + timedelta(hours=30)) == 0


def test_follow_and_delete_connection(client, db, make_user, social):
    a, b = make_user("A"), make_user("B")
    assert client.post(f"/v1/requests/connections/{b.id}/follow", headers=auth(a)).status_code == 403
    connect(client, a, b)
    assert client.post(f"/v1/requests/connections/{b.id}/follow", headers=auth(a)).status_code == 200
    assert social.follows[a.mastodon_account_id] == {b.mastodon_account_id}
    assert client.get("/v1/requests/connections", headers=auth(a)).json() == [b.id]
    assert client.delete(f"/v1/requests/connections/{a.id}", headers=auth(b)).status_code == 204
    assert client.get("/v1/requests/connections", headers=auth(a)).json() == []


def test_handlers(client, db, make_user):
    from agora.core import events as ev

    a, b, c = make_user("A"), make_user("B"), make_user("C")
    connect(client, a, b)
    client.post("/v1/requests", json={"to_user_id": c.id}, headers=auth(a))
    ev.publish(db, "moderation.blocked", {"blocker_id": b.id, "blocked_id": a.id})
    assert not api.are_connected(db, a.id, b.id)
    assert api.has_pending(db, a.id, c.id)
    ev.publish(db, "user.deleted", {"user_id": c.id})
    assert not api.has_pending(db, a.id, c.id)
    assert "requests" in api.export_user_data(db, a.id)


def test_group_interview(client, db, make_user):
    admin, m, new, outsider = make_user("Adm"), make_user("M"), make_user("New"), make_user("Out")
    g = groups.create_group(db, "Real", admin.id, [m.id])
    db.commit()
    body = {"group_id": g.id, "newcomer_id": new.id}
    assert client.post("/v1/requests/group-interviews", json=body, headers=auth(m)).status_code == 403
    r = client.post("/v1/requests/group-interviews", json=body, headers=auth(admin))
    assert r.status_code == 201, r.text
    iid = r.json()["id"]
    assert client.post(f"/v1/requests/interviews/{iid}/rate", json={"good_fit": True}, headers=auth(m)).status_code == 200
    assert client.post(f"/v1/requests/interviews/{iid}/rate", json={"good_fit": True}, headers=auth(outsider)).status_code == 404
    assert client.get(f"/v1/requests/group-interviews/{iid}/ratings", headers=auth(admin)).json() == {"yes": 1, "no": 0}
    assert client.post(f"/v1/requests/group-interviews/{iid}/decide", json={"admit": True}, headers=auth(m)).status_code == 403
    # third-pass audit N2: the newcomer is invited, not added; admission waits for their accept
    assert client.post(f"/v1/requests/group-interviews/{iid}/decide", json={"admit": True}, headers=auth(admin)).status_code == 409
    (inv,) = client.get("/v1/groups/invites/mine", headers=auth(new)).json()
    assert client.post(f"/v1/groups/invites/{inv['id']}/accept", headers=auth(new)).status_code == 200
    d = client.post(f"/v1/requests/group-interviews/{iid}/decide", json={"admit": True}, headers=auth(admin))
    assert d.json()["decision"] == "admitted"
    db.expire_all()
    assert groups.is_member(db, g.id, new.id)
    assert client.post(f"/v1/requests/group-interviews/{iid}/decide", json={"admit": False}, headers=auth(admin)).status_code == 409


def test_starter_questions_fallback_and_profile(db, make_user, monkeypatch):
    a, b = make_user("A"), make_user("B")
    qs = intro.starter_questions(db, a.id, b.id)
    assert 3 <= len(qs) <= 5
    import sys
    import types

    mod = types.ModuleType("agora.modules.profile.api")
    mod.get_profile = lambda db, u: {"topics": ["imaging"], "methods": ["microscopy"], "open_questions": ["why?"]}
    monkeypatch.setitem(sys.modules, "agora.modules.profile", types.ModuleType("agora.modules.profile"))
    monkeypatch.setitem(sys.modules, "agora.modules.profile.api", mod)
    qs = intro.starter_questions(db, a.id, b.id)
    assert any("imaging" in q for q in qs) and len(qs) <= 5


def test_interviews_list_private(client, db, make_user):
    a, b, c = make_user("A"), make_user("B"), make_user("C")
    _, iv = connect(client, a, b)
    client.post(f"/v1/requests/interviews/{iv['id']}/rate", json={"good_fit": False, "note": "secret"}, headers=auth(b))
    rows = client.get("/v1/requests/interviews", headers=auth(a)).json()
    assert len(rows) == 1 and rows[0]["id"] == iv["id"]
    assert rows[0]["other_user_id"] == b.id and rows[0]["other_display_name"] == "B"
    assert rows[0]["conversation_id"] == iv["conversation_id"] and rows[0]["jitsi_url"] and rows[0]["created_at"]
    assert rows[0]["my_rating_done"] is False and rows[0]["my_rating_due"] is False
    assert "secret" not in str(rows) and "good_fit" not in str(rows)
    assert client.get("/v1/requests/interviews", headers=auth(c)).json() == []
    assert client.post(f"/v1/requests/interviews/{iv['id']}/rate", json={"good_fit": True}, headers=auth(c)).status_code == 404
    iv_row = db.get(__import__("agora.modules.requests.models", fromlist=["Interview"]).Interview, iv["id"])
    iv_row.rate_due_at = utcnow() - timedelta(hours=1)
    db.commit()
    assert client.get("/v1/requests/interviews", headers=auth(a)).json()[0]["my_rating_due"] is True


def test_decline_note(client, db, make_user, monkeypatch):
    a, b, c = make_user("A"), make_user("B"), make_user("C")
    r1 = client.post("/v1/requests", json={"to_user_id": b.id}, headers=auth(a)).json()["id"]
    d = client.post(f"/v1/requests/{r1}/decline", json={"note": "not now", "share_note": False}, headers=auth(b)).json()
    assert d["status"] == "declined" and d["decline_note"] == "not now"
    assert "decline_note" not in client.get(f"/v1/requests/{r1}", headers=auth(a)).json()
    assert client.get(f"/v1/requests/{r1}", headers=auth(c)).status_code == 404
    r2 = client.post("/v1/requests", json={"to_user_id": c.id}, headers=auth(a)).json()["id"]
    client.post(f"/v1/requests/{r2}/decline", json={"note": "busy", "share_note": True}, headers=auth(c))
    assert client.get(f"/v1/requests/{r2}", headers=auth(a)).json()["decline_note"] == "busy"
    # no body still works; moderation applies
    r3 = client.post("/v1/requests", json={"to_user_id": b.id}, headers=auth(c)).json()["id"]
    assert client.post(f"/v1/requests/{r3}/decline", headers=auth(b)).json()["status"] == "declined"
    r4 = client.post("/v1/requests", json={"to_user_id": c.id}, headers=auth(b)).json()["id"]
    import agora.modules.moderation.api as mod
    monkeypatch.setattr(mod, "check_text", lambda t: (False, ["x"]))
    assert client.post(f"/v1/requests/{r4}/decline", json={"note": "bad"}, headers=auth(c)).status_code == 400
    assert client.post(f"/v1/requests/{r4}/decline", headers=auth(a)).status_code == 404


def test_connections_detail(client, db, make_user):
    a, b = make_user("A"), make_user("B")
    _, iv = connect(client, a, b)
    assert client.get("/v1/requests/connections", headers=auth(a)).json() == [b.id]
    d = client.get("/v1/requests/connections?detail=true", headers=auth(b)).json()
    assert d == [{"user_id": a.id, "display_name": "A", "conversation_id": iv["conversation_id"]}]
