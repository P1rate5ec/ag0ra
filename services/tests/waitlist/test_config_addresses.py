"""Production opening rules and address normalisation."""
import pytest

from agora.core.config import get_settings
from agora.modules.waitlist import config, service
from agora.modules.waitlist.addresses import InvalidEmail, normalise_email


@pytest.fixture
def production(monkeypatch):
    monkeypatch.setenv("AGORA_ENV", "production")
    monkeypatch.setenv("AGORA_WAITLIST_OPEN", "1")
    get_settings.cache_clear()
    yield monkeypatch
    get_settings.cache_clear()


def test_production_stays_closed_until_the_owner_fills_the_sender_blanks(production):
    probs = config.problems()
    assert len(probs) == 6 and not config.is_open()
    assert any("AGORA_SMTP_FROM" in p for p in probs) and any("PRIVACY_REVIEWED" in p for p in probs)
    assert any("SENDER_NAME" in p for p in probs) and any("SENDER_ADDRESS" in p for p in probs)
    with pytest.raises(Exception) as exc:
        service.join(None, "a@example.org", "mathematics", None, True, "x")  # type: ignore[arg-type]
    assert getattr(exc.value, "status_code", None) == 403
    production.setenv("AGORA_WAITLIST_SENDER_NAME", "Example Sender Inc.")
    production.setenv("AGORA_WAITLIST_SENDER_ADDRESS", "1 Example Street, Halifax NS, Canada")
    production.setenv("AGORA_WAITLIST_EMAIL", "smtp")
    production.setenv("AGORA_SMTP_HOST", "smtp.agora-research.ca")
    production.setenv("AGORA_SMTP_FROM", "Agora <no-reply@agora-research.ca>")
    production.setenv("AGORA_WEB_URL", "https://app.agora-research.ca")
    assert config.problems() == [("AGORA_WAITLIST_PRIVACY_REVIEWED=1 is not set (a lawyer must review the waitlist "
                                 "section of the Privacy policy first; docs/NEEDS_HUMAN.md)")] and not config.is_open()
    production.setenv("AGORA_WAITLIST_PRIVACY_REVIEWED", "1")
    assert config.problems() == [] and config.is_open()
    production.setenv("AGORA_WAITLIST_OPEN", "0")
    assert not config.is_open()


def test_outside_production_open_needs_only_the_switch(monkeypatch):
    assert not config.is_open() and config.problems() == []
    monkeypatch.setenv("AGORA_WAITLIST_OPEN", "true")
    assert config.is_open()
    assert "development only" in service.status()["consent"]["text"]["en"]


@pytest.mark.parametrize("raw,want", [
    (" Ada@Example.ORG ", "ada@example.org"),
    ("first.last+tag@sub.example.co.uk", "first.last+tag@sub.example.co.uk"),
    ("élise@exemple.québec", None),  # non-ASCII local part refused
    ("a@bücher.example", "a@xn--bcher-kva.example"),
])
def test_normalise(raw, want):
    if want is None:
        with pytest.raises(InvalidEmail):
            normalise_email(raw)
    else:
        assert normalise_email(raw) == want


@pytest.mark.parametrize("raw", ["", "plain", "a@b", "a@@b.org", "a..b@example.org", ".a@example.org",
                                 "a@-x.org", "a@x-.org", "a@x.1", '"q"@example.org', "a@[127.0.0.1]",
                                 "a\u0000@example.org", "a@exa mple.org", "a" * 65 + "@example.org"])
def test_refused(raw):
    with pytest.raises(InvalidEmail) as exc:
        normalise_email(raw)
    assert raw.strip() not in str(exc.value) or not raw.strip()
