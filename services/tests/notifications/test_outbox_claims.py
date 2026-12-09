"""Kimi audit H8 (one sender per outbox row, lease recovery, idempotency keys) and M3 (stable cursor, ref dedup)."""
import json
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from agora.core.ids import utcnow
from agora.modules.notifications import claim, emailer, mail, providers, service
from agora.modules.notifications.models import EmailOutbox, NotificationItem, PushOutbox
from tests.conftest import auth

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


@pytest.fixture
def fake():
    f = providers.FakeProvider()
    providers.set_providers({"ios": f, "android": f, "web": f})
    yield f
    providers.set_providers(None)


@pytest.fixture
def outbox():
    f = emailer.FakeEmailSender()
    emailer.set_email_sender(f)
    yield f
    emailer.set_email_sender(None)


# ---- H8 ----------------------------------------------------------------------------------------

def test_claimed_push_row_is_not_sent_by_a_second_sender(db, make_user, fake):
    # Real "now": send_test processes the outbox at the wall clock, so a lease taken at the fixed NOW expired once the
    # clock passed NOW + LEASE (a time bomb found by the integration run on 2026-12-07).
    now = utcnow()
    u = make_user()
    service.register_device(db, u.id, "ios", "t1")
    service.deliver(db, u.id, "x", "hello", now=now)
    row = db.execute(select(PushOutbox)).scalar_one()
    held = claim.claim(db, PushOutbox, row.id, now)  # sender A holds it (e.g. mid-send)
    assert held is not None and held.status == "sending"
    assert claim.claim(db, PushOutbox, row.id, now) is None  # nobody else can take it
    assert service.process_outbox(db, now=now)["sent"] == 0  # the worker skips it
    assert service.send_test(db, u.id)["sent"] == 1  # the member's test send only sends its own new row
    assert [m.title for _t, m in fake.sent] == ["Test notification from Agora"]


def test_crash_after_claim_recovers_after_the_lease_with_the_same_key(db, make_user, fake):
    u = make_user()
    service.register_device(db, u.id, "ios", "t1")
    service.deliver(db, u.id, "x", "hello", now=NOW)
    row = db.execute(select(PushOutbox)).scalar_one()
    assert claim.claim(db, PushOutbox, row.id, NOW) is not None  # the sender dies here (maybe after sending)
    assert service.process_outbox(db, now=NOW + claim.LEASE - timedelta(seconds=1))["sent"] == 0  # lease still held
    assert service.process_outbox(db, now=NOW + claim.LEASE + timedelta(seconds=1))["sent"] == 1  # recovered
    db.refresh(row)
    assert row.status == "sent" and row.claimed_by is None and row.attempts == 2
    assert fake.sent[0][1].collapse_id == row.id  # the resend carries the row's idempotency key


def test_stale_sender_cannot_overwrite_the_new_owner(db, make_user):
    u = make_user()
    service.deliver(db, u.id, "x", "hello", now=NOW)
    row = db.execute(select(PushOutbox)).scalar_one()
    first = claim.claim(db, PushOutbox, row.id, NOW).claimed_by
    second = claim.claim(db, PushOutbox, row.id, NOW + claim.LEASE + timedelta(seconds=1)).claimed_by
    assert first != second
    assert claim.finish(db, PushOutbox, row, first, status="failed") is False
    assert row.status == "sending" and row.claimed_by == second
    assert claim.finish(db, PushOutbox, row, second, status="sent") is True and row.status == "sent"


def test_rows_that_keep_crashing_give_up(db, make_user, fake):
    u = make_user()
    service.register_device(db, u.id, "ios", "t1")
    service.deliver(db, u.id, "x", "hello", now=NOW)
    row = db.execute(select(PushOutbox)).scalar_one()
    t = NOW
    for _ in range(service.MAX_ATTEMPTS):
        assert claim.claim(db, PushOutbox, row.id, t) is not None
        t += claim.LEASE + timedelta(seconds=1)
    assert service.process_outbox(db, now=t)["failed"] == 1
    assert fake.sent == [] and db.get(PushOutbox, row.id).status == "failed"


def test_email_claim_and_stable_message_id(db, make_user, outbox):
    u = make_user()
    row = mail.queue(db, u.id, "digest", "Subject", "text", NOW)
    assert claim.claim(db, EmailOutbox, row.id, NOW) is not None
    assert mail.process_email_outbox(db, now=NOW)["sent"] == 0 and outbox.sent == []
    assert mail.process_email_outbox(db, now=NOW + claim.LEASE + timedelta(seconds=1))["sent"] == 1
    assert outbox.sent[0].idempotency_key == row.id
    smtp = emailer.SmtpEmailSender("smtp.invalid", sender="Agora <no-reply@agora.test>")
    built = smtp.build(outbox.sent[0])
    assert built["Message-ID"] == f"<{row.id}.notifications@agora.test>"
    assert smtp.build(outbox.sent[0])["Message-ID"] == built["Message-ID"]  # a resend is the same message
    assert len(built.get_all("Message-ID")) == 1


def test_provider_idempotency_headers():
    msg = providers.PushMessage(title="T", collapse_id="row123")
    seen: list = []
    apns_key = _ec_pem()
    apns = providers.APNsProvider(apns_key, "K", "TEAM", "org.agora.app",
                                  lambda r: seen.append(r) or providers.HttpResponse(200))
    assert apns.send("tok", msg).status == providers.OK
    assert seen[-1].headers["apns-collapse-id"] == "row123"
    fcm = providers.FCMProvider({"project_id": "p", "client_email": "e", "private_key": ""},
                                lambda r: seen.append(r) or providers.HttpResponse(200))
    fcm._access = ("tok", 1e12)
    assert fcm.send("devtok", msg).status == providers.OK
    android = json.loads(seen[-1].body)["message"]["android"]
    assert android == {"collapse_key": "row123", "notification": {"tag": "row123"}}


def _ec_pem() -> str:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode()


# ---- M3 ----------------------------------------------------------------------------------------

def test_equal_timestamps_page_without_skips_or_repeats(client, db, make_user):
    u = make_user()
    for i in range(7):
        service.deliver(db, u.id, "x", f"t{i}", now=NOW)  # all on the same instant
    service.deliver(db, u.id, "x", "newer", now=NOW + timedelta(seconds=1))
    service.deliver(db, u.id, "x", "older", now=NOW - timedelta(seconds=1))
    db.commit()
    seen, cursor, pages = [], None, 0
    while True:
        q = "/v1/notifications?limit=3" + (f"&cursor={cursor}" if cursor else "")
        r = client.get(q, headers=auth(u)).json()
        seen += [i["id"] for i in r["items"]]
        assert r["next_before"] == r["next_cursor"]
        cursor, pages = r["next_cursor"], pages + 1
        if not cursor:
            break
    assert len(seen) == len(set(seen)) == 9 and pages == 4
    titles = [db.get(NotificationItem, i).title for i in seen]
    assert titles[0] == "newer" and titles[-1] == "older"
    # older clients: pass next_before back as `before` and get the same pages
    r1 = client.get("/v1/notifications?limit=3", headers=auth(u)).json()
    r2 = client.get(f"/v1/notifications?limit=3&before={r1['next_before']}", headers=auth(u)).json()
    assert [i["id"] for i in r1["items"] + r2["items"]] == seen[:6]


def test_legacy_iso_before_still_works_and_bad_cursor_is_400(client, db, make_user):
    u = make_user()
    service.deliver(db, u.id, "x", "old", now=NOW - timedelta(hours=1))
    service.deliver(db, u.id, "x", "new", now=NOW)
    db.commit()
    r = client.get("/v1/notifications", params={"before": NOW.isoformat()}, headers=auth(u)).json()
    assert [i["title"] for i in r["items"]] == ["old"]
    assert client.get("/v1/notifications?cursor=c1.!!!", headers=auth(u)).status_code == 400
    assert client.get("/v1/notifications?before=yesterday", headers=auth(u)).status_code == 400


def test_same_reference_is_stored_once(db, make_user):
    u = make_user()
    assert service.deliver(db, u.id, "chat.message", "a", ref="chat:1") is not None
    assert service.deliver(db, u.id, "chat.message", "a", ref="chat:1") is None
    db.add(NotificationItem(user_id=u.id, kind="x", title="t", ref=None))  # NULL refs never collide
    db.add(NotificationItem(user_id=u.id, kind="x", title="t", ref=None))
    db.flush()
    assert db.query(NotificationItem).filter_by(ref="chat:1").count() == 1
