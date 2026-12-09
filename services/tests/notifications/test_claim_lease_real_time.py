"""Review finding 1 (notifications): in a long outbox pass each row's lease runs from its own claim time (the pass's
clock plus real elapsed time), not from the pass's start, so a later row is never claimed with an expired lease."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from agora.modules.notifications import claim, emailer, mail, providers, service
from agora.modules.notifications.models import EmailOutbox, PushOutbox

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
SLOW = 10 * 60  # each provider call "takes" ten minutes: longer than the 5-minute lease


@pytest.fixture
def mono(monkeypatch):
    t = {"v": 1000.0}
    monkeypatch.setattr(claim.time, "monotonic", lambda: t["v"])
    return t


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def test_email_pass_claims_each_row_from_its_own_start(db, make_user, mono):
    leases: list[datetime] = []

    class Slow(emailer.FakeEmailSender):
        def send(self, email: emailer.Email) -> None:
            row = db.get(EmailOutbox, email.idempotency_key)
            leases.append(_aware(row.claimed_until))
            mono["v"] += SLOW
            super().send(email)

    emailer.set_email_sender(Slow())
    try:
        for _ in range(2):
            mail.queue(db, make_user().id, "x", "s", "t", now=NOW)
        db.flush()
        mail.process_email_outbox(db, now=NOW)
    finally:
        emailer.set_email_sender(None)
    assert len(leases) == 2
    assert leases[0] == NOW + claim.LEASE
    # the second row was claimed ten minutes into the pass: its lease ends LEASE after that, not already expired
    assert leases[1] == NOW + timedelta(seconds=SLOW) + claim.LEASE


def test_push_pass_claims_each_row_from_its_own_start(db, make_user, mono):
    leases: list[datetime] = []

    class Slow(providers.FakeProvider):
        def send(self, token, msg):  # type: ignore[no-untyped-def]
            row = db.get(PushOutbox, msg.collapse_id)
            leases.append(_aware(row.claimed_until))
            mono["v"] += SLOW
            return super().send(token, msg)

    f = Slow()
    providers.set_providers({"ios": f, "android": f, "web": f})
    try:
        for i in range(2):
            u = make_user()
            service.register_device(db, u.id, "ios", f"t{i}")
            service.deliver(db, u.id, "x", "hello", now=NOW)
        db.flush()
        assert len(db.execute(select(PushOutbox)).scalars().all()) == 2
        service.process_outbox(db, now=NOW)
    finally:
        providers.set_providers(None)
    assert leases == [NOW + claim.LEASE, NOW + timedelta(seconds=SLOW) + claim.LEASE]
