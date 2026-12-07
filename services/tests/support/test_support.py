from agora.core import events
from agora.core.models import EventLog
from agora.modules.support import api, service
from agora.modules.support.mailer import FakeMailer, set_mailer
from agora.modules.support.models import Ticket
from tests.conftest import auth

MOD = "moderator"
T = {"category": "bug", "subject": "Search is slow", "body": "Searching people takes ten seconds."}


def _notes(db, uid):
    return [e.payload for e in db.query(EventLog).filter(EventLog.type == "notify") if e.payload["user_id"] == uid]


def test_member_ticket_flow_and_staff_reply(client, db, make_user):
    m, staff = make_user(), make_user()
    r = client.post("/v1/support/tickets", headers=auth(m), json=T)
    assert r.status_code == 201
    tid = r.json()["id"]
    assert r.json()["status"] == "open" and r.json()["messages"][0]["body"] == T["body"]
    assert [t["id"] for t in client.get("/v1/support/tickets", headers=auth(m)).json()["items"]] == [tid]
    assert client.get("/v1/support/queue", headers=auth(m)).status_code == 403
    q = client.get("/v1/support/queue", headers=auth(staff, MOD)).json()["items"]
    assert q[0]["id"] == tid and q[0]["user_id"] == m.id
    r = client.post(f"/v1/support/queue/{tid}/reply", headers=auth(staff, MOD), json={"body": "Looking into it."})
    assert r.json()["status"] == "waiting"
    db.expire_all()
    assert _notes(db, m.id)[0]["kind"] == "support.reply"
    view = client.get(f"/v1/support/tickets/{tid}", headers=auth(m)).json()
    assert [x["from_staff"] for x in view["messages"]] == [False, True]
    assert "author_id" not in view["messages"][1]  # staff identity is not shown to members
    assert client.post(f"/v1/support/tickets/{tid}/close", headers=auth(m)).json()["status"] == "closed"
    assert client.post(f"/v1/support/tickets/{tid}/reply", headers=auth(m), json={"body": "Again"}).json()["status"] == "open"
    assert client.post(f"/v1/support/queue/{tid}/status", headers=auth(staff, MOD), json={"status": "closed"}).json()["status"] == "closed"


def test_other_members_cannot_see_ticket(client, make_user):
    a, b = make_user(), make_user()
    tid = client.post("/v1/support/tickets", headers=auth(a), json=T).json()["id"]
    assert client.get(f"/v1/support/tickets/{tid}", headers=auth(b)).status_code == 404
    assert client.post(f"/v1/support/tickets/{tid}/reply", headers=auth(b), json={"body": "x"}).status_code == 404


def test_validation_and_privacy_requests(client, db, make_user):
    m = make_user()
    assert client.post("/v1/support/tickets", headers=auth(m), json={**T, "body": "short"}).status_code == 422
    assert client.post("/v1/support/tickets", headers=auth(m), json={**T, "category": "nope"}).status_code == 422
    assert client.post("/v1/support/tickets", headers=auth(m), json={**T, "category": "privacy"}).status_code == 422
    r = client.post("/v1/support/tickets", headers=auth(m), json={**T, "category": "privacy", "privacy_kind": "access"})
    assert r.status_code == 201 and r.json()["due_by"] and r.json()["privacy_kind"] == "access"
    other = client.post("/v1/support/tickets", headers=auth(m), json={**T, "privacy_kind": "delete"}).json()
    assert other["privacy_kind"] is None and other["due_by"] is None
    staff = make_user()
    q = client.get("/v1/support/queue", headers=auth(staff, MOD)).json()["items"]
    assert q[0]["category"] == "privacy"  # deadline-bound requests first


def test_member_daily_cap(client, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_SUPPORT_DAILY_CAP", "2")
    m = make_user()
    for _ in range(2):
        assert client.post("/v1/support/tickets", headers=auth(m), json=T).status_code == 201
    assert client.post("/v1/support/tickets", headers=auth(m), json=T).status_code == 429


def test_agents_and_unchecked_members_refused(client, make_user):
    agent = make_user(is_agent=True)
    assert client.post("/v1/support/tickets", headers=auth(agent), json=T).status_code == 403
    kid = make_user(adult_confirmed=False, age_checked=True)
    assert client.post("/v1/support/tickets", headers=auth(kid), json=T).status_code == 201
    unchecked = make_user(adult_confirmed=False)
    assert client.post("/v1/support/tickets", headers=auth(unchecked), json=T).status_code == 403


def test_signed_out_contact_account_only_rate_limited_no_raw_ip(client, db, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_SUPPORT_SIGNED_OUT_DAILY_CAP", "2")
    mailer = FakeMailer()
    set_mailer(mailer)
    try:
        body = {"email": "Locked@Example.org", "subject": "Can't sign in", "body": "My passkey device was lost."}
        r = client.post("/v1/support/contact", json=body)
        assert r.status_code == 201 and r.json()["received"]
        assert client.post("/v1/support/contact", json={**body, "category": "billing"}).status_code == 401
        assert client.post("/v1/support/contact", json={**body, "email": "nope"}).status_code == 422
        assert client.post("/v1/support/contact", json={**body, "email": "b@example.org"}).status_code == 201
        assert client.post("/v1/support/contact", json={**body, "email": "c@example.org"}).status_code == 429
        db.expire_all()
        t = db.query(Ticket).filter(Ticket.source == "signed_out").first()
        assert t.contact_email == "locked@example.org" and t.user_id is None
        assert t.sender_key and "testclient" not in t.sender_key and len(t.sender_key) == 32
        staff = make_user()
        client.post(f"/v1/support/queue/{t.id}/reply", headers=auth(staff, MOD), json={"body": "Reset sent."})
        assert mailer.sent == [("locked@example.org", "Re: Can't sign in", "Reset sent.")]
    finally:
        set_mailer(None)


def test_sender_key_groups_prefix_and_never_contains_ip():
    a, b = service.sender_key("203.0.113.5"), service.sender_key("203.0.113.77")
    assert a == b and "203" not in a
    assert service.sender_key("198.51.100.1") != a


def test_export_and_erase_on_delete(client, db, make_user):
    m = make_user()
    client.post("/v1/support/tickets", headers=auth(m), json=T)
    out = api.export_user_data(db, m.id)
    assert out["tickets"][0]["messages"][0]["body"] == T["body"]
    assert api.open_ticket_count(db, m.id) == 1
    events.publish(db, "user.deleted", {"user_id": m.id})
    db.commit()
    assert api.export_user_data(db, m.id) == {"tickets": []}


def test_categories_public(client):
    r = client.get("/v1/support/categories").json()
    assert "privacy" in r["categories"] and r["signed_out_categories"] == ["account"]
