"""The confirmation job under failure (M2): an outage keeps sign-ups, a possibly-sent message is never sent twice,
a crashed worker's claim is recovered, and staff see failure counts without any address."""
from datetime import timedelta

import pytest
from sqlalchemy import select

from agora.core.ids import utcnow
from agora.modules.waitlist import jobs, mailer, service, staff, wording
from agora.modules.waitlist.models import WaitlistCounter, WaitlistEntry

V = wording.CURRENT_CONSENT


@pytest.fixture
def sender(monkeypatch):
    monkeypatch.setenv("AGORA_WAITLIST_OPEN", "1")
    monkeypatch.setenv("AGORA_WAITLIST_SENDER_NAME", "Example Sender Inc.")
    monkeypatch.setenv("AGORA_WAITLIST_SENDER_ADDRESS", "1 Example Street, Halifax NS B3H 0A0, Canada")
    fake = mailer.FakeSender()
    mailer.set_sender(fake)
    yield fake
    mailer.set_sender(None)


def _join(db, *addresses: str) -> None:
    for a in addresses:
        service.join(db, a, "mathematics", None, True, V)
    db.commit()


def _run(db, now=None) -> dict:
    out = jobs.send_due_confirmations(db, now=now)
    db.commit()
    db.expire_all()
    return out


def _rows(db) -> dict[str, WaitlistEntry]:
    db.expire_all()
    return {e.email: e for e in db.scalars(select(WaitlistEntry))}


def _counter(db, name: str) -> int:
    db.expire_all()
    row = db.scalar(select(WaitlistCounter).where(WaitlistCounter.name == name))
    return row.value if row else 0


class CountingFake(mailer.FakeSender):
    def __init__(self) -> None:
        super().__init__()
        self.attempts = 0

    def send(self, mail, hand_off=None):
        self.attempts += 1
        return super().send(mail, hand_off)


def test_outage_before_hand_off_keeps_every_sign_up_and_backs_off(db, sender):
    fake = CountingFake()
    mailer.set_sender(fake)
    _join(db, "p1@example.org", "p2@example.org", "p3@example.org")
    fake.fail_with = ConnectionRefusedError("relay down")  # nothing reached any server
    t0 = utcnow()
    out = _run(db, t0)
    assert out["sent"] == 0 and out["deferred"] == 1 and out["failed"] == 0
    assert fake.attempts == 1  # the batch stops at the first relay failure: no hammering
    rows = _rows(db)
    assert len(rows) == 3  # nobody's sign-up is deleted by an outage
    assert all(e.status == "pending" and e.confirmation_sent_at is None and e.confirm_token_hash is None
               for e in rows.values())  # the claim is released
    assert _counter(db, "send_failed") == 0 and _counter(db, "send_deferred") == 1
    # backing off: the next minute does not even try
    assert _run(db, t0 + timedelta(seconds=30))["sent"] == 0 and fake.attempts == 1
    fake.fail_with = None
    out = _run(db, t0 + timedelta(minutes=5))
    assert out["sent"] == 3 and fake.attempts == 4 and len(fake.sent) == 3
    assert sorted(m.to for m in fake.sent) == ["p1@example.org", "p2@example.org", "p3@example.org"]
    assert _run(db, t0 + timedelta(minutes=10))["sent"] == 0 and len(fake.sent) == 3  # still one message each


def test_back_off_grows_and_resets_after_a_success(db, sender):
    _join(db, "p1@example.org")
    sender.fail_with = OSError("relay down")
    t = utcnow()
    waits = []
    for _ in range(4):
        _run(db, t)
        waits.append(jobs.next_attempt_at(db) - t)
        t = jobs.next_attempt_at(db)
    assert waits == [timedelta(minutes=1), timedelta(minutes=2), timedelta(minutes=4), timedelta(minutes=8)]
    sender.fail_with = None
    assert _run(db, t)["sent"] == 1
    assert jobs.next_attempt_at(db) is None


def test_failure_after_hand_off_deletes_and_never_sends_again(db, sender):
    _join(db, "p1@example.org", "p2@example.org")
    sender.fail_after_hand_off = OSError("connection lost during DATA")  # the relay may have accepted it
    out = _run(db)
    assert out["failed"] == 2 and out["deferred"] == 0
    assert _rows(db) == {} and _counter(db, "send_failed") == 2
    sender.fail_after_hand_off = None
    assert _run(db)["sent"] == 0 and sender.sent == []


def test_permanent_refusal_deletes(db, sender):
    _join(db, "p1@example.org", "p2@example.org")
    sender.fail_with = mailer.Refused(550)
    out = _run(db)
    assert out["refused"] == 2 and out["deferred"] == 0 and _rows(db) == {}
    assert _counter(db, "send_refused") == 2


def test_explicit_temporary_refusal_after_data_releases(db, sender):
    _join(db, "p1@example.org")
    sender.fail_after_hand_off = mailer.NotSent(451)  # the relay answered "not accepted, try later"
    assert _run(db)["deferred"] == 1
    assert _rows(db)["p1@example.org"].status == "pending"


def test_crashed_worker_claim_is_recovered_without_a_duplicate(db, sender, monkeypatch):
    _join(db, "before@example.org", "after@example.org")
    long_ago = utcnow() - timedelta(minutes=30)
    rows = _rows(db)
    # worker died after its claim, before the hand-off: nothing was sent
    rows["before@example.org"].status, rows["before@example.org"].confirmation_sent_at = "claimed", long_ago
    rows["before@example.org"].confirm_token_hash = "a" * 64
    # worker died after the hand-off: the message may be in the inbox
    rows["after@example.org"].status, rows["after@example.org"].confirmation_sent_at = "handed_off", long_ago
    rows["after@example.org"].confirm_token_hash = "b" * 64
    db.commit()
    out = _run(db)
    assert out["requeued"] == 1 and out["lost"] == 1 and out["sent"] == 1
    assert [m.to for m in sender.sent] == ["before@example.org"]  # never the possibly-sent one
    rows = _rows(db)
    assert set(rows) == {"before@example.org"} and _counter(db, "send_failed") == 1
    # the person whose outcome is unknown can simply join again (not a silent no-op for 14 days)
    _join(db, "after@example.org")
    assert _run(db)["sent"] == 1 and [m.to for m in sender.sent] == ["before@example.org", "after@example.org"]


def test_a_fresh_claim_is_left_alone(db, sender):
    _join(db, "p1@example.org")
    row = _rows(db)["p1@example.org"]
    row.status, row.confirmation_sent_at, row.confirm_token_hash = "claimed", utcnow() - timedelta(minutes=2), "c" * 64
    db.commit()
    out = _run(db)
    assert out["requeued"] == 0 and out["sent"] == 0 and sender.sent == []


def test_a_worker_that_wakes_after_its_claim_was_recovered_sends_nothing(db, sender):
    """A worker paused between claim and hand-off while another recovers the row: the hand-off is a compare-and-set
    on the claim's token hash, so only one of them can ever pass it."""
    _join(db, "p1@example.org")

    class Paused(mailer.FakeSender):
        def send(self, mail, hand_off=None):
            jobs.recover_stale_claims(db, utcnow() + timedelta(hours=1))  # the other worker re-queues the claim
            return super().send(mail, hand_off)

    mailer.set_sender(Paused())
    out = _run(db)
    assert out["sent"] == 0 and out["deferred"] == 1 and mailer.get_sender().sent == []  # type: ignore[attr-defined]
    mailer.set_sender(sender)
    assert _run(db, utcnow() + timedelta(minutes=5))["sent"] == 1 and len(sender.sent) == 1


def test_confirm_during_the_send_window_is_kept(db, sender):
    import re

    _join(db, "p1@example.org")

    class FastClicker(mailer.FakeSender):
        def send(self, mail, hand_off=None):
            super().send(mail, hand_off)
            token = re.search(r"/waitlist/confirm#token=([A-Za-z0-9_-]+)", mail.text).group(1)
            service.confirm(db, token)  # the person clicked before the job recorded the outcome

    mailer.set_sender(FastClicker())
    assert _run(db)["sent"] == 1
    assert _rows(db)["p1@example.org"].status == "confirmed"


def test_join_while_claimed_changes_nothing(db, sender):
    _join(db, "p1@example.org")
    row = _rows(db)["p1@example.org"]
    row.status, row.confirmation_sent_at, row.confirm_token_hash = "claimed", utcnow(), "d" * 64
    db.commit()
    _join(db, "p1@example.org")
    assert len(_rows(db)) == 1 and _rows(db)["p1@example.org"].status == "claimed"


def test_summary_shows_failures_without_addresses(db, sender):
    _join(db, "p1@example.org", "p2@example.org")
    sender.fail_with = TimeoutError("relay timeout")
    t = utcnow()
    _run(db, t)
    s = staff.summary(db)
    sending = s["sending"]
    assert sending["deferred_total"] == 1 and sending["consecutive_deferrals"] == 1
    assert sending["last_failure_at"] == t.isoformat() and sending["next_attempt_at"] == (t + timedelta(minutes=1)).isoformat()
    assert sending["in_flight"] == 0 and sending["maybe_sent_deleted"] == 0 and sending["refused_deleted"] == 0
    assert "@" not in str(s) and "TimeoutError" not in str(s)
