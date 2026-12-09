"""Production mail settings (M3), the privacy-review switch (M7), odd unsubscribe tokens (L1), the audited summary
(L9) and equal database work for a new and a known address (L10)."""
import pytest
from sqlalchemy import event, select

from agora.core.config import get_settings
from agora.core.db import get_engine
from agora.modules.waitlist import config, jobs, mailer, service, wording
from agora.modules.waitlist.models import WaitlistEntry
from tests.conftest import auth

V = wording.CURRENT_CONSENT
GOOD = {
    "AGORA_WAITLIST_OPEN": "1",
    "AGORA_WAITLIST_SENDER_NAME": "Example Sender Inc.",
    "AGORA_WAITLIST_SENDER_ADDRESS": "1 Example Street, Halifax NS B3H 0A0, Canada",
    "AGORA_WAITLIST_EMAIL": "smtp",
    "AGORA_WAITLIST_PRIVACY_REVIEWED": "1",
    "AGORA_SMTP_HOST": "smtp.agora-research.ca",
    "AGORA_SMTP_PORT": "587",
    "AGORA_SMTP_FROM": "Agora <no-reply@agora-research.ca>",
    "AGORA_WEB_URL": "https://app.agora-research.ca",
}


@pytest.fixture
def production(monkeypatch):
    monkeypatch.setenv("AGORA_ENV", "production")
    for k, v in GOOD.items():
        monkeypatch.setenv(k, v)
    get_settings.cache_clear()
    yield monkeypatch
    get_settings.cache_clear()
    mailer.set_sender(None)


def test_a_complete_production_setup_opens(production):
    assert config.problems() == [] and config.is_open()


def test_the_reviewed_proof_of_concept_setup_stays_closed(production):
    production.setenv("AGORA_SMTP_HOST", "localhost")
    production.delenv("AGORA_SMTP_FROM")
    production.setenv("AGORA_WAITLIST_SENDER_ADDRESS", "-")
    production.setenv("AGORA_WAITLIST_SENDER_NAME", "Qz")
    probs = " | ".join(config.problems())
    for name in ("AGORA_SMTP_HOST", "AGORA_SMTP_FROM", "AGORA_WAITLIST_SENDER_ADDRESS", "AGORA_WAITLIST_SENDER_NAME"):
        assert name in probs
    assert not config.is_open() and "Qz" not in probs  # setting names only, never values
    assert len(config.problems()) == 4


@pytest.mark.parametrize("host", ["localhost", "LOCALHOST", "127.0.0.1", "::1", "0.0.0.0", "mail.localhost",
                                  "smtp.invalid", "relay", "smtp.example.org", "mailpit.test"])
def test_smtp_host_must_be_a_real_relay(production, host):
    production.setenv("AGORA_SMTP_HOST", host)
    assert any("AGORA_SMTP_HOST" in p for p in config.problems())


@pytest.mark.parametrize("sender", ["", "Agora <no-reply@localhost>", "no-reply@agora.invalid", "a@example.com",
                                    "Agora <no-reply@example.org>", "x@mail.example.net", "Agora", "a@b",
                                    "no-reply@agora.local", "a@agora.test", "Agora <a@agora-research.ca>\r\nBcc: x@y.org"])
def test_smtp_from_must_be_an_explicit_real_domain(production, sender):
    production.setenv("AGORA_SMTP_FROM", sender)
    assert any("AGORA_SMTP_FROM" in p for p in config.problems())


@pytest.mark.parametrize("port,ok", [("587", True), ("465", True), ("25", True), ("abc", False), ("0", False),
                                     ("70000", False)])
def test_smtp_port(production, port, ok):
    production.setenv("AGORA_SMTP_PORT", port)
    assert (not any("AGORA_SMTP_PORT" in p for p in config.problems())) is ok


@pytest.mark.parametrize("name,address,ok", [
    ("Example Sender Inc.", "1 Example Street, Halifax NS B3H 0A0, Canada", True),
    ("Jo", "1 Example Street, Halifax NS B3H 0A0, Canada", False),
    ("---", "1 Example Street, Halifax NS B3H 0A0, Canada", False),
    ("Example Sender Inc.", "-", False),
    ("Example Sender Inc.", "Halifax, Canada", False),  # too short
    ("Example Sender Inc.", "Somewhere in Nova Scotia, Canada", False),  # no civic number, box or postal code
    ("Example Sender Inc.", "PO Box 1234, Station Central, Halifax NS", True),
])
def test_sender_identity_must_be_plausible(production, name, address, ok):
    production.setenv("AGORA_WAITLIST_SENDER_NAME", name)
    production.setenv("AGORA_WAITLIST_SENDER_ADDRESS", address)
    names_flagged = any("SENDER_NAME" in p or "SENDER_ADDRESS" in p for p in config.problems())
    assert names_flagged is not ok


def test_privacy_section_must_be_acknowledged(production):
    production.delenv("AGORA_WAITLIST_PRIVACY_REVIEWED")
    assert any("AGORA_WAITLIST_PRIVACY_REVIEWED" in p for p in config.problems()) and not config.is_open()


def test_production_sender_uses_the_configured_from_and_implicit_tls(production):
    production.setenv("AGORA_SMTP_PORT", "465")
    mailer.set_sender(None)
    s = mailer.get_sender()
    assert isinstance(s, mailer.SmtpSender) and s.sender == GOOD["AGORA_SMTP_FROM"] and s.port == 465


def test_the_job_sends_nothing_when_production_mail_settings_are_wrong(production, db):
    service.join(db, "ada@example.org", "mathematics", None, True, V)
    db.commit()
    fake = mailer.FakeSender()
    mailer.set_sender(fake)
    production.setenv("AGORA_SMTP_FROM", "Agora <no-reply@localhost>")
    out = jobs.send_due_confirmations(db)
    db.commit()
    assert out["sent"] == 0 and fake.sent == [] and out.get("blocked") == 1
    db.expire_all()
    assert db.scalar(select(WaitlistEntry)).confirmation_sent_at is None  # untouched: sent once settings are fixed


def test_outside_production_none_of_this_applies(monkeypatch):
    monkeypatch.setenv("AGORA_WAITLIST_OPEN", "1")
    assert config.problems() == [] and config.is_open()


# ---- L1: odd unsubscribe tokens ---------------------------------------------------------------------------------

@pytest.mark.parametrize("token", ["abc.é", "é.abc", "abc.\u0000", "a" * 65 + ".x", ".", "abc.", ".abc", "abc",
                                   "abc.def.ghi", "abc." + "é" * 32])
def test_odd_unsubscribe_tokens_are_a_plain_400(client, token):
    assert service.entry_id_from_token(token) is None
    r = client.post("/v1/waitlist/unsubscribe", json={"token": token})
    assert r.status_code == 400 and "not valid" in r.json()["detail"]
    r = client.post("/v1/waitlist/unsubscribe/one-click", params={"token": token})
    assert r.status_code == 400


def test_a_real_token_still_works():
    entry_id = "0123456789abcdef0123456789abcdef"
    assert service.entry_id_from_token(service.unsubscribe_token(entry_id)) == entry_id
    assert service.entry_id_from_token(service.unsubscribe_token(entry_id)[:-1] + "A") in (None,)


# ---- L9: the summary is audited ---------------------------------------------------------------------------------

def test_summary_is_audited_without_addresses(client, db, make_user):
    from agora.modules.staffaudit.models import StaffAccess

    admin = make_user("Admin")
    assert client.get("/v1/waitlist/admin/summary", headers=auth(admin, "admin")).status_code == 200
    db.expire_all()
    rows = list(db.scalars(select(StaffAccess).where(StaffAccess.staff_user_id == admin.id)))
    assert [r.action for r in rows] == ["waitlist.summary"] and rows[0].subject_user_ids == []


# ---- L10: the same database work for a new and a known address -------------------------------------------------

def _statements(db, address: str) -> list[str]:
    seen: list[str] = []

    def record(conn, cursor, statement, params, context, executemany):
        seen.append(statement.split()[0].upper() + " " + statement.split("waitlist_", 1)[-1].split()[0])

    event.listen(get_engine(), "before_cursor_execute", record)
    try:
        service.join(db, address, "mathematics", None, True, V)
        db.commit()
    finally:
        event.remove(get_engine(), "before_cursor_execute", record)
    return seen


def test_join_does_the_same_statements_for_a_new_and_a_known_address(db, monkeypatch):
    monkeypatch.setenv("AGORA_WAITLIST_OPEN", "1")
    _statements(db, "warm@example.org")  # first call creates the counter rows
    new = _statements(db, "new@example.org")
    known = _statements(db, "new@example.org")
    assert new == known, (new, known)
    assert any(s.startswith("INSERT") for s in new) and any(s.startswith("UPDATE") for s in new)  # always a write
    db.expire_all()
    assert len(list(db.scalars(select(WaitlistEntry)))) == 2
