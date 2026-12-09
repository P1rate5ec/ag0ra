"""The release registry itself (third-pass N3; Kimi Phase 0 items 1, 6)."""
import json

from agora.core import release
from agora.core.config import get_settings

KIMI_CORE = {"account", "bridge", "feed", "governance", "groups", "integrations", "matching", "meet", "moderation",
             "notifications", "profile", "requests", "search", "security", "staffaudit", "support", "tripwire"}
# added after the Kimi matrix: chat teen filter, engine reconciliation, and the Chats screen (chat lane, Kimi Phase 2
# item 4; the founder's launch core "group + feed + chat")
INFRA_CORE = {"chat", "chatfilter", "reconcile", "waitlist"}
MONEY = {"payments", "escrow", "lookthenpay"}


def test_every_module_is_in_the_manifest_and_only_the_core_is_on(launch):
    data = json.loads(release.DEFAULT_MANIFEST.read_text())
    assert set(data["modules"]) == set(release.discover_modules())  # a new module must be classified
    st = release.state()
    assert not st.warnings and not st.problems
    on = {n for n, m in st.modules.items() if m.running}
    assert on == KIMI_CORE | INFRA_CORE
    assert {n for n, e in data["modules"].items() if e.get("money")} == MONEY
    assert release.CORE_FALLBACK == KIMI_CORE | INFRA_CORE


def test_money_modules_stay_off_without_payment_activation(launch):
    launch.setenv("AGORA_FEATURES_ENABLED", "escrow,payments=beta,lookthenpay=labs,neutralground=labs")
    st = release.state()
    for m in MONEY:
        assert st.modules[m].channel == "off"
        assert "AGORA_PAYMENTS_ACTIVATED" in st.modules[m].reason
    assert st.channel("neutralground") == "labs"
    launch.setenv("AGORA_PAYMENTS_ACTIVATED", "1")
    assert release.channel("escrow") == "ga" and release.channel("payments") == "beta"
    assert release.channel("lookthenpay") == "labs"  # requires escrow + neutralground: both on now


def test_requires_turns_a_dependent_module_off(launch):
    launch.setenv("AGORA_FEATURE_VAULT", "labs")
    st = release.state()
    assert st.channel("vault") == "off" and "seal" in st.modules["vault"].reason
    launch.setenv("AGORA_FEATURE_SEAL", "labs")
    assert release.channel("vault") == "labs"


def test_env_overrides_and_their_mistakes(launch):
    launch.setenv("AGORA_FEATURES_ENABLED", "missingpiece=alpha,nosuchthing,vault=sideways")
    launch.setenv("AGORA_FEATURE_FRONTDESK", "beta")
    launch.setenv("AGORA_FEATURE_PROFILE", "off")  # a core module cannot be switched off
    st = release.state()
    assert st.channel("missingpiece") == "alpha" and st.channel("frontdesk") == "beta"
    assert st.channel("profile") == "core"
    text = " | ".join(st.problems)
    assert "nosuchthing" in text and "sideways" in text and "profile is a core module" in text


def test_all_mode_is_refused_in_production(launch):
    launch.setenv("AGORA_FEATURES_ENABLED", "all")
    launch.setenv("AGORA_ENV", "production")
    get_settings.cache_clear()
    try:
        assert any("not allowed in production" in p for p in release.problems())
    finally:
        launch.delenv("AGORA_ENV")
        get_settings.cache_clear()


def test_unreadable_manifest_fails_closed(launch, tmp_path):
    bad = tmp_path / "m.json"
    bad.write_text("{not json")
    launch.setenv("AGORA_RELEASE_MANIFEST", str(bad))
    st = release.reload()
    assert st.problems  # production refuses to start on these
    assert {n for n, m in st.modules.items() if m.running} == release.CORE_FALLBACK
    assert st.channel("escrow") == "off" and st.channel("vault") == "off"


def test_cohorts(launch):
    from agora.core.auth import Principal

    launch.setenv("AGORA_FEATURE_MISSINGPIECE", "alpha")
    launch.setenv("AGORA_RELEASE_COHORT_LABS", "u-labs")
    launch.setenv("AGORA_RELEASE_COHORT_BETA", "u-beta")
    launch.setenv("AGORA_FEATURE_COHORT_MISSINGPIECE", "u-one")
    may = release.may_use
    assert may("missingpiece", Principal("u-labs"))  # labs testers see alpha features
    assert not may("missingpiece", Principal("u-beta"))  # beta testers do not
    assert may("missingpiece", Principal("u-one"))  # the module's own cohort
    assert may("missingpiece", Principal("x", roles={"agora-alpha"}))  # Keycloak cohort role
    assert may("missingpiece", Principal("x", roles={"moderator"}))  # staff
    assert not may("missingpiece", Principal("x"))
    assert not may("missingpiece", None)
    assert not may("vault", Principal("x", roles={"admin"}))  # off is off, staff included


def test_fake_providers_of_off_modules_do_not_block_production(launch):
    from agora.core.config import Settings, fake_provider_problems

    s = Settings(env="production")
    text = " ".join(fake_provider_problems(s))
    assert "escrow_card" not in text and "payments_card" not in text and "neutralground" not in text
    assert "chat would use a fake" in text or "chat" in text  # core providers are still required
    launch.setenv("AGORA_PAYMENTS_ACTIVATED", "1")
    launch.setenv("AGORA_FEATURE_ESCROW", "labs")
    assert "escrow_card" in " ".join(fake_provider_problems(s))
