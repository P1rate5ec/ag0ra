"""Production refuses fake providers (wire lane): settings-only checks plus the create_app / worker refusal."""
from __future__ import annotations

import pytest

from agora.core.config import FAKE_KEYS, Settings, get_settings, selected_fakes


@pytest.fixture(autouse=True)
def _every_module_running(monkeypatch):
    """These checks are about every provider: run them with every module on (core.release). Under the launch manifest
    the fakes of switched-off modules are deliberately not refused (tests/release/test_registry.py)."""
    monkeypatch.setenv("AGORA_FEATURES_ENABLED", "all")
    monkeypatch.setenv("AGORA_PAYMENTS_ACTIVATED", "1")

SAFE = {"dev_auth": False, "secrets_key": "k", "internal_webhook_secret": "real-secret", "database_url": "postgresql+psycopg://x/y"}

# Every feature switched to its real provider (placeholder credentials; nothing is contacted).
REAL = {
    **SAFE, "anthropic_api_key": "sk-test", "zulip_url": "http://zulip", "mastodon_url": "http://masto",
    "mastodon_oauth_client_id": "id", "mastodon_oauth_client_secret": "secret",
    "escrow_card_provider": "stripe", "escrow_stripe_secret_key": "sk_test_x",
    "escrow_chain_provider": "bitcoin_core", "escrow_btc_rpc_url": "http://btc:18443", "escrow_btc_rpc_user": "u",
    "escrow_btc_rpc_password": "p",
    "payments_card_provider": "stripe", "payments_stripe_secret_key": "sk_test_x",
    "payments_crypto_provider": "btcpay", "payments_btcpay_url": "http://btcpay", "payments_btcpay_api_key": "k",
    "payments_btcpay_store_id": "s",
    "neutralground_provider": "container", "workspaces_access": "public",
    "publishing_real": "1", "zenodo_token": "t", "crossref_prefix": "10.5555", "crossref_login": "l",
    "ftlabs_backend": "torch", "ftlabs_artifact_dir": "/a", "ftlabs_dataset_dir": "/d",
    "integrations_live": "1", "allow_fake_providers": "publishing_orcid",
    "public_base_url": "https://api.agora.example", "oidc_issuer": "https://id.agora.example/realms/agora",
    "apns_key_path": "/k.p8", "apns_key_id": "K", "apns_team_id": "T", "fcm_service_account": "/sa.json",
    "zenodo_url": "https://zenodo.org/api", "crossref_url": "https://doi.crossref.org/servlet/deposit",
    "escrow_btc_network": "mainnet", "embedding_model": "nomic-ai/nomic-embed-text-v1.5", "seal_tsa_url": "https://tsa.example/tsr", "seal_timestamp_network": True,
    # isolation checks (core/config.py isolation_problems)
    "key_dir": "/var/lib/agora-keys", "neutralground_image": "python@sha256:" + "a" * 64,
    "neutralground_executor": "remote", "neutralground_executor_url": "https://exec.internal",
    "neutralground_job_signing_key": "x", "jitsi_base_url": "https://meet.agora.example",
}


def test_prod_alias_is_production():
    assert Settings(env="prod").env == "production" and Settings(env="prod").is_production
    assert Settings(env="PRODUCTION").is_production and not Settings(env="dev").is_production


def test_dev_and_test_never_complain_about_fakes():
    assert Settings(env="dev").problems() == []
    assert Settings(env="test", dev_auth=True).problems() == []


def test_production_with_defaults_lists_every_fake():
    probs = Settings(env="production", **SAFE).problems()
    text = " ".join(probs)
    for key in ("llm", "chat", "feed", "escrow_card", "escrow_chain", "payments_card", "payments_crypto",
                "neutralground", "travelinganalysis", "score", "referee", "workspace_mesh", "publishing_zenodo",
                "publishing_doi", "publishing_orcid", "ftlabs", "integrations", "rosetta", "embeddings"):
        assert f"{key} would use a fake provider" in text, key
    assert "AGORA_ALLOW_FAKE_PROVIDERS" in text


def test_production_all_real_is_clean():
    assert Settings(env="production", **REAL).problems() == []


def test_allow_list_accepts_fakes_knowingly_and_rejects_unknown_keys():
    s = Settings(env="production", **{**REAL, "escrow_card_provider": "fake",
                                      "allow_fake_providers": "publishing_orcid, escrow_card"})
    assert s.problems() == []
    s = Settings(env="production", **{**REAL, "allow_fake_providers": "publishing_orcid,nonsense"})
    assert any("unknown keys" in p for p in s.problems())


def test_flagged_features_only_checked_when_flag_on():
    assert "coopmodel" not in selected_fakes(Settings(**REAL))
    assert "outsidetesters" not in selected_fakes(Settings(**REAL))
    assert "workspace_storage" not in selected_fakes(Settings(**REAL))
    on = Settings(env="production", **{**REAL, "flag_coopmodel": "1", "flag_outside_testers": "1",
                                       "flag_workspace_storage": "1"})
    text = " ".join(on.problems())
    assert "coopmodel would use a fake" in text and "outsidetesters would use a fake" in text
    assert "workspace_storage would use a fake" in text


def test_container_ground_switches_ta_score_referee_together():
    fakes = selected_fakes(Settings(**{**REAL, "neutralground_provider": "fake"}))
    assert {"neutralground", "travelinganalysis", "score"} <= set(fakes) and "referee" not in fakes  # key -> local
    fakes = selected_fakes(Settings(**{**REAL, "anthropic_api_key": "", "referee_runner": "hosted"}))
    assert "referee" in fakes


def test_real_provider_without_credentials_is_refused():
    s = Settings(env="production", **{**REAL, "escrow_stripe_secret_key": ""})
    assert any("AGORA_ESCROW_STRIPE_SECRET_KEY is missing" in p for p in s.problems())
    s = Settings(env="production", **{**REAL, "seal_tsa_url": "https://tsa.example/tsr", "seal_timestamp_network": False})
    assert any("AGORA_SEAL_TIMESTAMP_NETWORK" in p for p in s.problems())
    assert Settings(env="production", **{**REAL, "seal_tsa_url": "https://tsa.example/tsr",
                                         "seal_timestamp_network": True}).problems() == []


def test_fake_keys_cover_every_check():
    assert set(selected_fakes(Settings(env="production", flag_coopmodel="1", flag_outside_testers="1",
                                       flag_workspace_storage="1", flag_lookthenpay="1",
                                       flag_escrow_stablecoin="1", flag_labrefs="1"))) <= set(FAKE_KEYS)


def test_round2_gaps_ltp_ground_stablecoin_tailscale_and_workspace_store():
    """Review 736d350 round 2 'production fake gating gaps'."""
    on = selected_fakes(Settings(**{**REAL, "flag_lookthenpay": "1", "flag_escrow_stablecoin": "1"}))
    assert "lookthenpay" not in on and "escrow_stablecoin" in on  # auto + container ground = sealed
    assert "lookthenpay" in selected_fakes(Settings(**{**REAL, "flag_lookthenpay": "1", "neutralground_provider": "fake"}))
    assert "lookthenpay" not in selected_fakes(Settings(**{**REAL, "flag_lookthenpay": "1", "ltp_ground": "sealed"}))
    assert "lookthenpay" in selected_fakes(Settings(**{**REAL, "flag_lookthenpay": "1", "ltp_ground": "fake"}))
    mesh = selected_fakes(Settings(**{**REAL, "workspaces_access": "mesh", "mesh_provider": "tailscale"}))
    assert "workspace_mesh" in mesh
    assert "workspace_storage" in selected_fakes(Settings(**{**REAL, "workspaces_enable_real_provider": "1"}))
    # round 1 leftovers: hashing embedder, labrefs ORCID stub
    assert "embeddings" in selected_fakes(Settings(**{**REAL, "embedding_model": ""}))
    assert "labrefs_orcid" in selected_fakes(Settings(**{**REAL, "flag_labrefs": "1"}))


def test_create_app_refuses_fake_escrow_in_production(monkeypatch):
    from agora.main import create_app

    for k, v in REAL.items():
        monkeypatch.setenv(f"AGORA_{k.upper()}", str(v))
    monkeypatch.setenv("AGORA_ENV", "prod")
    monkeypatch.setenv("AGORA_DEV_AUTH", "0")
    monkeypatch.setenv("AGORA_ESCROW_CARD_PROVIDER", "fake")
    get_settings.cache_clear()
    try:
        with pytest.raises(RuntimeError, match="escrow_card would use a fake provider"):
            create_app()
    finally:
        get_settings.cache_clear()


def test_worker_refuses_too(monkeypatch):
    import sys

    from agora import worker

    monkeypatch.setenv("AGORA_ENV", "production")
    monkeypatch.setattr(sys, "argv", ["agora.worker", "--once"])
    get_settings.cache_clear()
    try:
        with pytest.raises(SystemExit, match="unsafe settings"):
            worker.main()
    finally:
        get_settings.cache_clear()


def test_zulip_admin_from_core_settings(monkeypatch):
    from agora.modules.bridge.zulip_client import ZulipBridge

    monkeypatch.setenv("AGORA_ZULIP_URL", "http://zulip.invalid")
    monkeypatch.setenv("AGORA_ZULIP_BOT_EMAIL", "bot@x")
    monkeypatch.setenv("AGORA_ZULIP_BOT_API_KEY", "botkey")
    monkeypatch.setenv("AGORA_ZULIP_ADMIN_EMAIL", "admin@x")
    monkeypatch.setenv("AGORA_ZULIP_ADMIN_API_KEY", "adminkey")
    get_settings.cache_clear()
    assert get_settings().zulip_admin_email == "admin@x"
    b = ZulipBridge.from_settings()
    assert b._admin_client is not b._client and b._admin_client.auth is not None
    get_settings.cache_clear()


@pytest.mark.parametrize("change, needle", [
    ({"public_base_url": "http://localhost:8000"}, "AGORA_PUBLIC_BASE_URL"),
    ({"oidc_issuer": "http://localhost:8080/realms/agora"}, "AGORA_OIDC_ISSUER"),
    ({"fcm_service_account": ""}, "phone push"),
    ({"apns_key_id": ""}, "phone push"),
    ({"zenodo_url": ""}, "AGORA_ZENODO_URL"),
    ({"crossref_url": ""}, "AGORA_CROSSREF_URL"),
    ({"escrow_btc_network": "regtest"}, "AGORA_ESCROW_BTC_NETWORK"),
    ({"seal_tsa_url": "", "seal_timestamp_network": False}, "AGORA_SEAL_TSA_URL"),
    # the dev default (public Jitsi) and its variants fail closed (test-server lesson, integration 2026-12-07)
    ({"jitsi_base_url": "https://meet.jit.si"}, "AGORA_JITSI_BASE_URL"),
    ({"jitsi_base_url": "https://MEET.JIT.SI/"}, "AGORA_JITSI_BASE_URL"),
    ({"jitsi_base_url": "https://8x8.vc"}, "AGORA_JITSI_BASE_URL"),
    ({"jitsi_base_url": ""}, "AGORA_JITSI_BASE_URL"),
])
def test_production_refuses_dev_and_sandbox_defaults(change, needle):
    probs = Settings(env="production", **{**REAL, **change}).problems()
    assert any(needle in p for p in probs), probs


def test_production_jitsi_default_is_refused_and_own_jitsi_is_fine():
    assert any("AGORA_JITSI_BASE_URL" in p for p in Settings(env="production", **SAFE).problems())
    for own in ("https://meet.agora.example", "https://notjit.si.example.org"):
        probs = Settings(env="production", **{**REAL, "jitsi_base_url": own}).problems()
        assert not any("AGORA_JITSI_BASE_URL" in p for p in probs), probs
    assert Settings(env="dev").problems() == []  # dev keeps the public default


def test_production_explicit_opt_outs_accept_no_push_and_self_attested_seals():
    s = Settings(env="production", **{**REAL, "fcm_service_account": "", "push_disabled": True,
                                      "seal_tsa_url": "", "seal_timestamp_network": False,
                                      "seal_allow_self_attested": True})
    assert s.problems() == []


def test_regtest_needs_the_explicit_test_server_opt_out():
    assert Settings(env="production", **{**REAL, "escrow_btc_network": "regtest",
                                         "escrow_btc_allow_regtest": True}).problems() == []
    probs = Settings(env="production", **{**REAL, "escrow_btc_network": "signet",
                                          "escrow_btc_allow_regtest": True}).problems()
    assert any("AGORA_ESCROW_BTC_NETWORK" in p for p in probs), probs
