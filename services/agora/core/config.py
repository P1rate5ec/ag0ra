"""Settings, read from AGORA_* environment variables."""
import re
from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PRODUCTION_NAMES = ("production", "prod")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AGORA_", env_file=".env", extra="ignore")

    env: str = "dev"  # dev | test | production ("prod" is accepted and read as "production")
    database_url: str = "sqlite+pysqlite:///./agora-dev.db"
    redis_url: str | None = None
    public_base_url: str = "http://localhost:8000"

    # Auth (Keycloak OIDC). dev_auth accepts "Bearer dev:<user_id>[:role,role]" and must be off in production.
    dev_auth: bool = False
    oidc_issuer: str = "http://localhost:8080/realms/agora"
    oidc_audience: str = "agora-api"
    oidc_jwks_url: str | None = None

    # Bridges. Empty URL means the in-memory fake is used.
    zulip_url: str = ""
    zulip_bot_email: str = ""
    zulip_bot_api_key: str = ""
    # Human realm admin for the endpoints Zulip refuses to bots (creating bots). Empty = the bridge bot is used.
    zulip_admin_email: str = ""
    zulip_admin_api_key: str = ""
    mastodon_url: str = ""
    mastodon_admin_token: str = ""
    # Feed engine account linking (LIVE-002): members sign in to the feed engine through Keycloak (it creates their
    # account), then Agora gets their token via the engine's OAuth consent, using Agora's registered OAuth app.
    # Public URL = what the member's browser uses (defaults to mastodon_url, which may be an in-network address).
    mastodon_public_url: str = ""
    mastodon_oauth_client_id: str = ""
    mastodon_oauth_client_secret: str = ""
    mastodon_oauth_scopes: str = "read write"
    # Where the engine sends the browser back; default {public_base_url}/v1/account/feed/callback.
    mastodon_oauth_redirect_uri: str = ""
    # Optional web page to land on after linking (gets ?feed=linked or ?feed=error&reason=...). Empty = JSON answer.
    feed_link_done_url: str = ""
    jitsi_base_url: str = "https://meet.jit.si"

    # AI. Empty key means the fake LLM is used.
    anthropic_api_key: str = ""
    embedding_dim: int = 256
    # Self-hosted embedding model run in-process with fastembed (pip install ".[embeddings]"). Empty = the offline
    # hashing embedder (tests, dev). A Matryoshka model (default suggestion: nomic-ai/nomic-embed-text-v1.5) is
    # truncated to embedding_dim, so the vector(256) columns stay as they are. No text leaves the server.
    embedding_model: str = ""
    embedding_cache_dir: str = ""

    internal_webhook_secret: str = "dev-secret-change-me"

    # HTTP hardening (added wave 2). Comma-separated origins; empty = no CORS headers.
    cors_origins: str = ""
    # Requests per minute per client IP for unauthenticated routes (webhooks, health); 0 disables.
    anon_rate_limit_per_minute: int = 120
    # Fernet key (urlsafe base64, 32 bytes) for secrets at rest, e.g. Mastodon user tokens. Empty in dev = derived
    # from internal_webhook_secret; required in production.
    secrets_key: str = ""

    # ---- Provider selection (wire lane). In production `problems()` refuses a feature left on its fake provider
    # unless the feature's key is listed in allow_fake_providers (comma-separated; keys in FAKE_KEYS below).
    allow_fake_providers: str = ""

    # Escrow (module escrow). card: fake | stripe (Stripe Connect). chain: fake | bitcoin_core (watcher + PSBT).
    escrow_card_provider: str = "fake"
    escrow_stripe_secret_key: str = ""
    escrow_stripe_webhook_secret: str = ""
    escrow_stripe_api_base: str = "https://api.stripe.com"
    escrow_chain_provider: str = "fake"
    escrow_btc_rpc_url: str = ""
    escrow_btc_rpc_user: str = ""
    escrow_btc_rpc_password: str = ""
    escrow_btc_network: str = "regtest"
    escrow_btc_wallet: str = "agora-watch"
    escrow_btc_fee_rate_sat_vb: float = 2.0
    escrow_btc_min_conf: int = 1
    escrow_btc_fee_address: str = ""  # Agora's revenue address for the platform-fee output
    # Explicit opt-out for a private TEST server whose node runs regtest (worthless coins): production then accepts
    # AGORA_ESCROW_BTC_NETWORK=regtest instead of refusing it. Never set this where real people deal.
    escrow_btc_allow_regtest: bool = False

    # Fine-tuning labs (module ftlabs). fake | torch (needs the `.[training]` extra on the training host).
    ftlabs_backend: str = "fake"
    ftlabs_artifact_dir: str = ""  # where adapters/weights/metrics are written (torch)
    ftlabs_dataset_dir: str = ""  # <dir>/<training_location>/train.txt + held_out.txt, staged by lab staff (torch)

    # Seal public timestamps: the TSA URL / calendars only work when this lets the server reach the network.
    seal_timestamp_network: bool = False
    seal_tsa_url: str = ""  # same env var the seal module reads
    seal_ots_calendars: str = ""

    # Rosetta's cross-field search: auto (OpenAlex only when AGORA_INTEGRATIONS_LIVE=1) | openalex | fake.
    rosetta_search: str = "auto"

    # Mirrors of module-owned switches (same AGORA_* env var the module reads), used only by the production check.
    integrations_live: str = ""  # "1" = real ORCID/OpenAlex/arXiv/Crossref clients (integrations/clients_more.py)
    payments_card_provider: str = "fake"  # fake | stripe   (payments/providers/__init__.py)
    payments_crypto_provider: str = "fake"  # fake | btcpay
    payments_stripe_secret_key: str = ""
    payments_btcpay_url: str = ""
    payments_btcpay_api_key: str = ""
    payments_btcpay_store_id: str = ""
    neutralground_provider: str = "fake"  # fake | container   (neutralground/config.py)
    ta_runner: str = "auto"  # auto | container | fake   (travelinganalysis/runner.py)
    score_scorer: str = "auto"  # auto | ground | fake   (score/scorer.py)
    referee_runner: str = "auto"  # auto | ground | local | hosted   (referee/runner.py)
    workspace_s3_endpoint: str = ""  # (workspaces/storage.py)
    workspace_s3_access_key: str = ""
    workspace_s3_secret_key: str = ""
    flag_workspace_storage: str = ""
    flag_lookthenpay: str = ""  # (lookthenpay/router.py)
    flag_labrefs: str = ""  # (labrefs/service.py: the ORCID employment check is a stub that finds nothing)
    ltp_ground: str = "auto"  # fake | sealed | auto (lookthenpay/checker.py)
    flag_escrow_stablecoin: str = ""  # (escrow/stablecoin.py: fake rail only)
    mesh_provider: str = "fake"  # fake | headscale | tailscale   (workspaces/mesh.py)
    headscale_url: str = ""
    headscale_api_key: str = ""
    workspaces_enable_real_provider: str = ""
    workspaces_access: str = "mesh"
    publishing_real: str = ""  # (publishing/clients.py)
    zenodo_token: str = ""
    crossref_prefix: str = ""
    crossref_login: str = ""
    flag_coopmodel: str = ""
    flag_outside_testers: str = ""
    # Production checks in problems() (review 736d350 round 2). Mirrors of module env vars, plus explicit opt-outs.
    apns_key_path: str = ""  # (notifications/providers.py) iOS push
    apns_key_id: str = ""
    apns_team_id: str = ""
    fcm_service_account: str = ""  # Android push
    push_disabled: bool = False  # AGORA_PUSH_DISABLED=true: run without phone push knowingly (in-app only)
    zenodo_url: str = ""  # (publishing/clients.py) empty = the module's SANDBOX default
    crossref_url: str = ""  # empty = the module's TEST deposit endpoint
    seal_allow_self_attested: bool = False  # true: seals without a public timestamp (Agora's own clock) accepted

    # ---- Operational hardening (lane 5): request body limits. Larger limit only for explicit upload routes.
    max_body_bytes: int = 1_048_576  # 1 MiB; 0 disables
    upload_max_body_bytes: int = 12_582_912  # 12 MiB, for UPLOAD_PATH_PATTERNS in agora.core.http
    # ---- Key separation and execution isolation (security lane 7; checked by isolation_problems below).
    # Key service for envelope encryption (core/crypto.py): auto | memory | local_file | vault_transit.
    # auto = local_file when key_dir is set, else memory (dev/tests only; production refuses it).
    key_service: str = "auto"
    key_dir: str = ""  # local_file: a directory OUTSIDE the database and its backups (0700)
    vault_addr: str = ""  # vault_transit: Vault/OpenBao address (transit engine)
    vault_token: str = ""
    vault_transit_mount: str = "transit"
    vault_key_prefix: str = "agora-"
    # What this process is: api | worker | executor. Only an executor host may drive Docker in production.
    role: str = "api"
    # Mirrors of Neutral Ground switches (same AGORA_NEUTRALGROUND_* env vars, neutralground/config.py).
    neutralground_executor: str = "local"  # local (this host's Docker) | remote (signed jobs to an executor host)
    neutralground_executor_url: str = ""
    neutralground_job_signing_key: str = ""  # api side: Ed25519 private key (base64, raw 32 bytes)
    neutralground_image: str = "python:3.12-alpine"
    neutralground_image_digest: str = ""

    @field_validator("env")
    @classmethod
    def _norm_env(cls, v: str) -> str:
        v = (v or "dev").strip().lower()
        return "production" if v in PRODUCTION_NAMES else v

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    @property
    def docs_enabled(self) -> bool:
        """/docs, /redoc and /openapi.json exist only outside production."""
        return not self.is_production

    @property
    def feed_oauth_redirect_uri(self) -> str:
        return self.mastodon_oauth_redirect_uri or f"{self.public_base_url.rstrip('/')}/v1/account/feed/callback"

    def problems(self) -> list[str]:
        """Settings that must never reach production. `create_app` refuses to start when env == "production"."""
        out: list[str] = []
        if self.env == "production":
            if self.dev_auth:
                out.append("AGORA_DEV_AUTH must be off in production")
            if not self.internal_webhook_secret or self.internal_webhook_secret == "dev-secret-change-me":
                out.append("AGORA_INTERNAL_WEBHOOK_SECRET must be set to a real secret in production")
            if not self.secrets_key:
                out.append("AGORA_SECRETS_KEY must be set in production")
            if self.mastodon_url and not (self.mastodon_oauth_client_id and self.mastodon_oauth_client_secret):
                out.append("AGORA_MASTODON_OAUTH_CLIENT_ID/SECRET must be set when AGORA_MASTODON_URL is (feed linking)")
            if self.database_url.startswith("sqlite"):
                out.append("AGORA_DATABASE_URL must point at Postgres in production")
            out += fake_provider_problems(self)
            # Dev/sandbox defaults that would otherwise run silently in production (review 736d350 round 2).
            for name, url in (("AGORA_PUBLIC_BASE_URL", self.public_base_url), ("AGORA_OIDC_ISSUER", self.oidc_issuer)):
                if "localhost" in url or "127.0.0.1" in url:
                    out.append(f"{name} must be the public https address in production (is {url})")
            if _public_jitsi(self.jitsi_base_url):
                out.append(f"AGORA_JITSI_BASE_URL must be Agora's own Jitsi in production (is {self.jitsi_base_url}: "
                           "the public service ignores Agora's room tokens and sees every meeting)")
            ios = bool(self.apns_key_path and self.apns_key_id and self.apns_team_id)
            if not (ios and self.fcm_service_account) and not self.push_disabled:
                out.append("phone push would be silently dropped by the fake provider: set AGORA_APNS_KEY_PATH/_KEY_ID/"
                           "_TEAM_ID and AGORA_FCM_SERVICE_ACCOUNT, or AGORA_PUSH_DISABLED=true to run without push")
            if _on(self.publishing_real) and self.zenodo_token and not self.zenodo_url:
                out.append("AGORA_ZENODO_URL must be set explicitly (the default is the Zenodo SANDBOX: test DOIs)")
            if _on(self.publishing_real) and self.crossref_prefix and not self.crossref_url:
                out.append("AGORA_CROSSREF_URL must be set explicitly (the default is Crossref's TEST deposit endpoint)")
            regtest_ok = self.escrow_btc_allow_regtest and self.escrow_btc_network == "regtest"
            if self.escrow_chain_provider.strip().lower() == "bitcoin_core" and self.escrow_btc_network not in (
                    "mainnet", "testnet") and not regtest_ok:
                out.append("AGORA_ESCROW_BTC_NETWORK must be set explicitly in production (default regtest: worthless "
                           "coins); mainnet for real deals, or AGORA_ESCROW_BTC_ALLOW_REGTEST=true on a private test server")
            if not (self.seal_tsa_url or self.seal_ots_calendars) and not self.seal_allow_self_attested:
                out.append("seals would only carry Agora's own clock: set AGORA_SEAL_TSA_URL or AGORA_SEAL_OTS_CALENDARS "
                           "(with AGORA_SEAL_TIMESTAMP_NETWORK=true), or AGORA_SEAL_ALLOW_SELF_ATTESTED=true")
            out += isolation_problems(self)
        return out


# Feature keys accepted by AGORA_ALLOW_FAKE_PROVIDERS.
FAKE_KEYS = ("llm", "chat", "feed", "escrow_card", "escrow_chain", "payments_card", "payments_crypto", "neutralground",
             "travelinganalysis", "score", "referee", "workspace_storage", "workspace_mesh", "publishing_zenodo",
             "publishing_doi", "publishing_orcid", "ftlabs", "coopmodel", "outsidetesters", "integrations", "rosetta",
             "lookthenpay", "escrow_stablecoin", "embeddings", "labrefs_orcid")


PUBLIC_JITSI_HOSTS = ("meet.jit.si", "jit.si", "8x8.vc")


def _public_jitsi(url: str) -> bool:
    """True for the public Jitsi service (the dev default) or an empty value: production fails closed on both."""
    from urllib.parse import urlsplit

    host = (urlsplit(url.strip() if "://" in url else f"https://{url.strip()}").hostname or "").lower().rstrip(".")
    return not host or any(host == h or host.endswith("." + h) for h in PUBLIC_JITSI_HOSTS)


def _on(v: str) -> bool:
    return v.strip() == "1"


def selected_fakes(s: Settings) -> dict[str, str]:
    """{feature key: how to switch it to a real provider} for every feature that would run on a fake with these
    settings. Mirrors each module's own selection logic (see the comments on the settings above)."""
    out: dict[str, str] = {}
    if not s.anthropic_api_key:
        out["llm"] = "set AGORA_ANTHROPIC_API_KEY (AI features would answer with the fake model)"
    if not s.zulip_url:
        out["chat"] = "set AGORA_ZULIP_URL (chat would be the in-memory fake)"
    if not s.mastodon_url:
        out["feed"] = "set AGORA_MASTODON_URL (the feed would be the in-memory fake)"
    if s.escrow_card_provider.strip().lower() == "fake":
        out["escrow_card"] = "set AGORA_ESCROW_CARD_PROVIDER=stripe with AGORA_ESCROW_STRIPE_SECRET_KEY"
    if s.escrow_chain_provider.strip().lower() == "fake":
        out["escrow_chain"] = "set AGORA_ESCROW_CHAIN_PROVIDER=bitcoin_core with AGORA_ESCROW_BTC_RPC_URL/_USER/_PASSWORD"
    if s.payments_card_provider.strip().lower() == "fake":
        out["payments_card"] = "set AGORA_PAYMENTS_CARD_PROVIDER=stripe with AGORA_PAYMENTS_STRIPE_SECRET_KEY"
    if s.payments_crypto_provider.strip().lower() == "fake":
        out["payments_crypto"] = "set AGORA_PAYMENTS_CRYPTO_PROVIDER=btcpay with AGORA_PAYMENTS_BTCPAY_*"
    ng = s.neutralground_provider.strip().lower() == "container"
    if not ng:
        out["neutralground"] = "set AGORA_NEUTRALGROUND_PROVIDER=container (needs Docker access)"
    ta = s.ta_runner.strip().lower()
    if not (ta == "container" or (ta == "auto" and ng)):
        out["travelinganalysis"] = "set AGORA_TA_RUNNER=container (or auto with the container Neutral Ground)"
    sc = s.score_scorer.strip().lower()
    if not (sc == "ground" or (sc == "auto" and ng)):
        out["score"] = "set AGORA_SCORE_SCORER=ground (or auto with the container Neutral Ground)"
    rf = s.referee_runner.strip().lower()
    if (rf == "hosted" or (rf == "auto" and not ng)) and not s.anthropic_api_key:
        out["referee"] = "set AGORA_REFEREE_RUNNER=ground or local (hosted without an AI key is the fake model)"
    # workspaces.api storage_* (House Exam) uses the store whatever the routes' flag says, once workspaces are real.
    if (_on(s.flag_workspace_storage) or _on(s.workspaces_enable_real_provider)) and not s.workspace_s3_endpoint:
        out["workspace_storage"] = "set AGORA_WORKSPACE_S3_ENDPOINT/_ACCESS_KEY/_SECRET_KEY (storage would be in memory)"
    # "tailscale" is a stub too: Agora cannot list, expire or police the group's nodes (workspaces/mesh.py).
    if s.workspaces_access.strip().lower() == "mesh" and s.mesh_provider.strip().lower() in ("fake", "tailscale"):
        out["workspace_mesh"] = ("set AGORA_MESH_PROVIDER=headscale with AGORA_HEADSCALE_URL/_API_KEY and "
                                 "AGORA_WORKSPACES_ENABLE_REAL_PROVIDER=1, or AGORA_WORKSPACES_ACCESS=public")
    if not (_on(s.publishing_real) and s.zenodo_token):
        out["publishing_zenodo"] = "set AGORA_PUBLISHING_REAL=1 with AGORA_ZENODO_TOKEN"
    if not (_on(s.publishing_real) and s.crossref_prefix and s.crossref_login):
        out["publishing_doi"] = "set AGORA_PUBLISHING_REAL=1 with AGORA_CROSSREF_PREFIX/_LOGIN/_PASSWORD"
    out["publishing_orcid"] = "no real ORCID push exists yet (needs per-user ORCID member-API tokens)"
    if s.ftlabs_backend.strip().lower() == "fake":
        out["ftlabs"] = "set AGORA_FTLABS_BACKEND=torch with AGORA_FTLABS_ARTIFACT_DIR and AGORA_FTLABS_DATASET_DIR"
    ltp = s.ltp_ground.strip().lower()
    if _on(s.flag_lookthenpay) and not (ltp == "sealed" or (ltp == "auto" and ng)):
        out["lookthenpay"] = "set AGORA_LTP_GROUND=sealed (or auto with the container Neutral Ground)"
    if _on(s.flag_escrow_stablecoin):
        out["escrow_stablecoin"] = "no real stablecoin rail exists yet; turn AGORA_FLAG_ESCROW_STABLECOIN off"
    if not s.embedding_model:
        out["embeddings"] = "set AGORA_EMBEDDING_MODEL (matching would use the offline hashing embedder)"
    if _on(s.flag_labrefs):
        out["labrefs_orcid"] = "no real ORCID employment check exists yet; ORCID evidence never verifies"
    if _on(s.flag_coopmodel):
        out["coopmodel"] = "no real training location exists yet; turn AGORA_FLAG_COOPMODEL off"
    if _on(s.flag_outside_testers):
        out["outsidetesters"] = "no real sealed room exists yet; turn AGORA_FLAG_OUTSIDE_TESTERS off"
    if not _on(s.integrations_live):
        out["integrations"] = "set AGORA_INTEGRATIONS_LIVE=1 (research imports would return nothing)"
    rs = s.rosetta_search.strip().lower()
    if rs == "fake" or (rs == "auto" and not _on(s.integrations_live)):
        out["rosetta"] = "set AGORA_ROSETTA_SEARCH=openalex (or AGORA_INTEGRATIONS_LIVE=1)"
    return out


def _misconfigured(s: Settings) -> list[str]:
    """A real provider is selected but its credentials are missing: it would fail at the first request."""
    out = []
    checks = [
        (s.escrow_card_provider == "stripe" and not s.escrow_stripe_secret_key, "AGORA_ESCROW_STRIPE_SECRET_KEY"),
        (s.escrow_chain_provider == "bitcoin_core"
         and not (s.escrow_btc_rpc_url and s.escrow_btc_rpc_user and s.escrow_btc_rpc_password),
         "AGORA_ESCROW_BTC_RPC_URL/_USER/_PASSWORD"),
        (s.payments_card_provider == "stripe" and not s.payments_stripe_secret_key, "AGORA_PAYMENTS_STRIPE_SECRET_KEY"),
        (s.payments_crypto_provider == "btcpay"
         and not (s.payments_btcpay_url and s.payments_btcpay_api_key and s.payments_btcpay_store_id),
         "AGORA_PAYMENTS_BTCPAY_URL/_API_KEY/_STORE_ID"),
        (s.mesh_provider == "headscale"
         and not (s.headscale_url and s.headscale_api_key and _on(s.workspaces_enable_real_provider)),
         "AGORA_HEADSCALE_URL/_API_KEY and AGORA_WORKSPACES_ENABLE_REAL_PROVIDER=1"),
        (bool(s.workspace_s3_endpoint) and not (s.workspace_s3_access_key and s.workspace_s3_secret_key),
         "AGORA_WORKSPACE_S3_ACCESS_KEY/_SECRET_KEY"),
        (s.ftlabs_backend == "torch" and not (s.ftlabs_artifact_dir and s.ftlabs_dataset_dir),
         "AGORA_FTLABS_ARTIFACT_DIR and AGORA_FTLABS_DATASET_DIR"),
        ((bool(s.seal_tsa_url) or bool(s.seal_ots_calendars)) and not s.seal_timestamp_network,
         "AGORA_SEAL_TIMESTAMP_NETWORK=true (a TSA URL or calendar is set but the server may not reach it)"),
    ]
    for bad, need in checks:
        if bad:
            out.append(f"a real provider is selected but {need} is missing")
    return out


def fake_provider_problems(s: Settings) -> list[str]:
    allowed = {k.strip() for k in s.allow_fake_providers.split(",") if k.strip()}
    unknown = sorted(allowed - set(FAKE_KEYS))
    out = [f"AGORA_ALLOW_FAKE_PROVIDERS has unknown keys {unknown}; known: {', '.join(FAKE_KEYS)}"] if unknown else []
    try:  # a fake used only by `off` modules can never be reached (core.release): no refusal for it
        from .release import idle_provider_keys

        idle = idle_provider_keys()
    except Exception:  # noqa: BLE001 - no usable manifest: release.problems() refuses startup on its own
        idle = set()
    for key, fix in selected_fakes(s).items():
        if key not in allowed and key not in idle:
            out.append(f"{key} would use a fake provider in production: {fix}, "
                       f"or add '{key}' to AGORA_ALLOW_FAKE_PROVIDERS to accept the fake knowingly")
    return out + _misconfigured(s)


DIGEST_PIN = re.compile(r"@sha256:[0-9a-f]{64}$")


def image_is_pinned(image: str, digest: str = "") -> bool:
    """True when the Neutral Ground image is referenced by content digest (name@sha256:<64 hex>)."""
    ref = f"{image.split('@', 1)[0]}@{digest}" if digest else image
    return bool(DIGEST_PIN.search(ref.strip()))


def isolation_problems(s: Settings) -> list[str]:
    """Production checks for key separation (Referee secrets) and Neutral Ground execution isolation."""
    out: list[str] = []
    ks = (s.key_service or "auto").strip().lower()
    if ks == "auto":
        ks = "local_file" if s.key_dir else "memory"
    if ks == "memory":
        out.append("AGORA_KEY_SERVICE is the dev in-memory key service: set AGORA_KEY_SERVICE=vault_transit "
                   "(AGORA_VAULT_ADDR/_TOKEN) or local_file with AGORA_KEY_DIR outside the database and its backups")
    elif ks == "local_file" and not s.key_dir:
        out.append("AGORA_KEY_DIR must be set for the local_file key service")
    elif ks == "vault_transit" and not (s.vault_addr and s.vault_token):
        out.append("AGORA_VAULT_ADDR and AGORA_VAULT_TOKEN must be set for the vault_transit key service")
    elif ks not in ("local_file", "vault_transit"):
        out.append(f"unknown AGORA_KEY_SERVICE {ks!r}")
    if s.neutralground_provider.strip().lower() == "container":
        if not image_is_pinned(s.neutralground_image, s.neutralground_image_digest.strip()):
            out.append("AGORA_NEUTRALGROUND_IMAGE must be pinned by digest in production (name@sha256:<64 hex>, "
                       "or set AGORA_NEUTRALGROUND_IMAGE_DIGEST)")
        ex = s.neutralground_executor.strip().lower()
        if ex == "local" and s.role.strip().lower() != "executor":
            out.append(f"AGORA_NEUTRALGROUND_EXECUTOR=local with AGORA_ROLE={s.role}: the control plane must not drive "
                       "Docker in production; set AGORA_NEUTRALGROUND_EXECUTOR=remote and run the execution worker "
                       "on a separate host")
        elif ex == "remote" and not (s.neutralground_executor_url and s.neutralground_job_signing_key):
            out.append("AGORA_NEUTRALGROUND_EXECUTOR_URL and AGORA_NEUTRALGROUND_JOB_SIGNING_KEY must be set for "
                       "the remote executor")
        elif ex not in ("local", "remote"):
            out.append(f"unknown AGORA_NEUTRALGROUND_EXECUTOR {ex!r}")
    return out


@lru_cache
def get_settings() -> Settings:
    return Settings()
