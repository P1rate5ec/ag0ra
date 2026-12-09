"""Waitlist: closed by default, double opt-in, no enumeration, one confirmation only, unsubscribe, expiry."""
import logging
import re
from datetime import timedelta

import pytest
from sqlalchemy import select

from agora.core.ids import utcnow
from agora.modules.waitlist import jobs, mailer, wording
from agora.modules.waitlist.models import WaitlistCounter, WaitlistEntry
from tests.conftest import auth

V = wording.CURRENT_CONSENT
ADDR = "ada.lovelace@example.org"
J = {"email": ADDR, "field": "mathematics", "consent": True, "consent_version": V, "lang": "en"}


@pytest.fixture
def sender(monkeypatch):
    monkeypatch.setenv("AGORA_WAITLIST_OPEN", "1")
    monkeypatch.setenv("AGORA_WAITLIST_SENDER_NAME", "Example Sender Inc.")
    monkeypatch.setenv("AGORA_WAITLIST_SENDER_ADDRESS", "1 Example Street, Halifax NS B3H 0A0, Canada")
    fake = mailer.FakeSender()
    mailer.set_sender(fake)
    yield fake
    mailer.set_sender(None)


def _send(db) -> dict:
    out = jobs.send_due_confirmations(db)
    db.commit()
    return {k: out[k] for k in ("sent", "failed")}


def _token(text: str, page: str) -> str:
    m = re.search(rf"/waitlist/{page}#token=([A-Za-z0-9_.-]+)", text)
    assert m, text
    return m.group(1)


def _counter(db, name: str) -> int:
    db.expire_all()
    row = db.scalar(select(WaitlistCounter).where(WaitlistCounter.name == name))
    return row.value if row else 0


def test_closed_by_default(client, db):
    st = client.get("/v1/waitlist/status").json()
    assert st["open"] is False and st["consent"]["version"] == V
    r = client.post("/v1/waitlist/join", json=J)
    assert r.status_code == 403 and r.json()["detail"] == "The waitlist is not open yet."
    assert db.scalar(select(WaitlistEntry)) is None


def test_double_opt_in_flow(client, db, sender):
    st = client.get("/v1/waitlist/status").json()
    assert st["open"] is True and "Example Sender Inc." in st["consent"]["text"]["en"]
    assert {f["key"] for f in st["fields"]} == set(wording.FIELDS) and st["field_other_max"] == 60
    r = client.post("/v1/waitlist/join", json={**J, "email": "  Ada.Lovelace@EXAMPLE.org "})
    assert r.status_code == 202 and r.json() == {"status": "check_inbox"}
    assert sender.sent == []  # never sent from the request: the job sends it
    assert _send(db) == {"sent": 1, "failed": 0}
    mail = sender.sent[0]
    assert mail.to == ADDR and mail.subject == wording.SUBJECT["en"]
    for must in ("Example Sender Inc.", "1 Example Street", "/contact", "14 days", "unsubscribe at any time"):
        assert must in mail.text
    assert mail.headers["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    assert "/v1/waitlist/unsubscribe/one-click?token=" in mail.headers["List-Unsubscribe"]
    token = _token(mail.text, "confirm")
    entry = db.scalar(select(WaitlistEntry))
    assert entry.status == "pending" and entry.confirm_token_hash != token and token not in str(vars(entry))
    assert entry.consent_version == V and entry.consent_sender.startswith("Example Sender Inc.") and entry.consented_at
    assert client.post("/v1/waitlist/confirm", json={"token": token}).json() == {"status": "confirmed"}
    assert client.post("/v1/waitlist/confirm", json={"token": token}).json() == {"status": "confirmed"}  # idempotent
    assert client.post("/v1/waitlist/confirm", json={"token": token + "x"}).status_code == 400
    db.expire_all()
    assert db.scalar(select(WaitlistEntry)).status == "confirmed"
    assert _send(db) == {"sent": 0, "failed": 0}


def test_no_enumeration_and_never_a_second_confirmation(client, db, sender, monkeypatch):
    monkeypatch.setenv("AGORA_WAITLIST_JOIN_PER_MINUTE_PER_ADDRESS", "10")
    first = client.post("/v1/waitlist/join", json=J)
    _send(db)
    again = client.post("/v1/waitlist/join", json={**J, "email": ADDR.upper(), "field": "physics_astronomy"})
    assert (again.status_code, again.json(), again.headers.get("content-length")) == \
        (first.status_code, first.json(), first.headers.get("content-length"))
    assert _send(db)["sent"] == 0 and len(sender.sent) == 1
    client.post("/v1/waitlist/confirm", json={"token": _token(sender.sent[0].text, "confirm")})
    third = client.post("/v1/waitlist/join", json=J)
    assert (third.status_code, third.json()) == (first.status_code, first.json())
    assert _send(db)["sent"] == 0 and len(sender.sent) == 1
    db.expire_all()
    assert db.scalar(select(WaitlistEntry)).field == "mathematics"  # a stranger cannot change someone's entry


def test_unsubscribe_deletes_at_once_and_counts_anonymously(client, db, sender, monkeypatch):
    client.post("/v1/waitlist/join", json=J)
    _send(db)
    token = _token(sender.sent[0].text, "unsubscribe")
    assert client.post("/v1/waitlist/unsubscribe", json={"token": token[:-2] + "xx"}).status_code == 400
    assert client.post("/v1/waitlist/unsubscribe", json={"token": token}).json() == {"status": "removed"}
    db.expire_all()
    assert db.scalar(select(WaitlistEntry)) is None and _counter(db, "unsubscribed") == 1
    assert client.post("/v1/waitlist/unsubscribe", json={"token": token}).json() == {"status": "removed"}
    assert _counter(db, "unsubscribed") == 1
    # works while the waitlist is closed, and through the RFC 8058 one-click address
    client.post("/v1/waitlist/join", json=J)
    _send(db)
    one_click = re.search(r"<([^>]+)>", sender.sent[1].headers["List-Unsubscribe"]).group(1)
    monkeypatch.setenv("AGORA_WAITLIST_OPEN", "0")
    r = client.post("/v1" + one_click.split("/v1", 1)[1], content=b"List-Unsubscribe=One-Click",
                    headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert r.status_code == 200 and r.json() == {"status": "removed"}
    db.expire_all()
    assert db.scalar(select(WaitlistEntry)) is None and _counter(db, "unsubscribed") == 2


def test_expiry_deletes_and_a_new_request_starts_over(client, db, sender):
    client.post("/v1/waitlist/join", json=J)
    _send(db)
    token = _token(sender.sent[0].text, "confirm")
    entry = db.scalar(select(WaitlistEntry))
    entry.expires_at = utcnow() - timedelta(minutes=1)
    db.commit()
    assert client.post("/v1/waitlist/confirm", json={"token": token}).status_code == 400
    assert jobs.purge_expired(db) == {"expired": 1}
    db.commit()
    assert db.scalar(select(WaitlistEntry)) is None and _counter(db, "expired") == 1
    assert client.post("/v1/waitlist/join", json=J).status_code == 202
    assert _send(db)["sent"] == 1 and len(sender.sent) == 2


def test_a_possibly_sent_message_deletes_the_sign_up_and_is_never_retried(client, db, sender):
    """Failures where the relay may have the message (more cases, and outages that keep sign-ups: test_sending.py)."""
    client.post("/v1/waitlist/join", json=J)
    sender.fail_after_hand_off = OSError("connection lost during DATA")
    assert _send(db) == {"sent": 0, "failed": 1}
    assert db.scalar(select(WaitlistEntry)) is None and _counter(db, "send_failed") == 1
    sender.fail_after_hand_off = None
    assert _send(db)["sent"] == 0 and sender.sent == []


@pytest.mark.parametrize("body,code", [
    ({"email": "not-an-address"}, 422), ({"email": "a@b"}, 422), ({"email": "a b@example.org"}, 422),
    ({"email": "x@" + "a" * 250 + ".org"}, 422), ({"consent": False}, 422), ({"consent_version": "old"}, 409),
    ({"field": "astrology"}, 422), ({"field_other": "x" * 61}, 422),
])
def test_validation(client, sender, body, code):
    r = client.post("/v1/waitlist/join", json={**J, **body})
    assert r.status_code == code, r.text
    assert ADDR not in r.text


def test_other_field_text_is_cleaned_and_only_kept_for_other(client, db, sender):
    client.post("/v1/waitlist/join", json={**J, "field": "other", "field_other": "  History of\n science\u200b  "})
    client.post("/v1/waitlist/join", json={**J, "email": "b@example.org", "field_other": "ignored"})
    rows = {e.email: e for e in db.scalars(select(WaitlistEntry))}
    assert rows[ADDR].field_other == "History of science" and rows["b@example.org"].field_other is None


def test_rate_limit_counts_attempts_whatever_the_address(client, sender, monkeypatch):
    monkeypatch.setenv("AGORA_WAITLIST_JOIN_PER_MINUTE", "2")
    assert client.post("/v1/waitlist/join", json=J).status_code == 202
    assert client.post("/v1/waitlist/join", json={**J, "email": "b@example.org"}).status_code == 202
    r = client.post("/v1/waitlist/join", json={**J, "email": "c@example.org"})
    assert r.status_code == 429


def test_per_address_limit(client, sender):
    codes = [client.post("/v1/waitlist/join", json=J).status_code for _ in range(3)]
    assert codes == [202, 202, 429]


def test_no_address_in_logs_and_no_ip_column(client, db, sender, caplog):
    caplog.set_level(logging.DEBUG)
    client.post("/v1/waitlist/join", json=J)
    _send(db)
    client.post("/v1/waitlist/unsubscribe", json={"token": _token(sender.sent[0].text, "unsubscribe")})
    assert ADDR not in caplog.text and "ada.lovelace" not in caplog.text.lower()
    cols = set(WaitlistEntry.__table__.columns.keys())
    assert not {c for c in cols if "ip" in c.split("_") or "address" in c}


def test_staff_routes(client, db, make_user, sender):
    admin, member, agent = make_user("Admin"), make_user("M"), make_user("Bot", is_agent=True)
    for email, field in ((ADDR, "mathematics"), ("b@example.org", "mathematics"), ("c@example.org", "psychology")):
        client.post("/v1/waitlist/join", json={**J, "email": email, "field": field})
    _send(db)
    for m in sender.sent[:2]:
        client.post("/v1/waitlist/confirm", json={"token": _token(m.text, "confirm")})
    assert client.get("/v1/waitlist/admin/summary").status_code == 401
    assert client.get("/v1/waitlist/admin/summary", headers=auth(member)).status_code == 403
    assert client.get("/v1/waitlist/admin/summary", headers=auth(agent, "admin")).status_code == 403
    s = client.get("/v1/waitlist/admin/summary", headers=auth(admin, "admin")).json()
    assert s["confirmed"] == 2 and s["confirmed_by_field"]["mathematics"] == 2 and s["pending"] == 1
    assert s["open"] is True and s["email"] == "fake" and "@" not in str(s)
    assert client.post("/v1/waitlist/admin/export", headers=auth(admin, "admin"), json={"reason": "x"}).status_code == 422
    items = client.post("/v1/waitlist/admin/export", headers=auth(admin, "admin"),
                        json={"reason": "launch invitation mailing"}).json()["items"]
    assert sorted(i["email"] for i in items) == sorted([ADDR, "b@example.org"])
    assert all(i["consent_version"] == V and "/waitlist/unsubscribe#token=" in i["unsubscribe_url"] for i in items)
    r = client.post("/v1/waitlist/admin/erase", headers=auth(admin, "admin"),
                    json={"email": "C@example.org", "reason": "erasure request by e-mail"})
    assert r.json() == {"removed": True} and _counter(db, "erased") == 1
    from agora.modules.staffaudit.models import StaffAccess

    db.expire_all()
    actions = [a.action for a in db.scalars(select(StaffAccess).where(StaffAccess.staff_user_id == admin.id))]
    assert sorted(actions) == ["waitlist.erase", "waitlist.export", "waitlist.summary"]
