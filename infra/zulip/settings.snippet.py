"""Zulip settings for Agora, as a Python snippet.

Some Zulip settings are dicts/tuples that cannot be set as plain SETTING_* variables. docker-zulip lets you pass a
Python expression through SETTING_<NAME> (https://zulip.readthedocs.io/projects/docker/en/latest/how-to/compose-settings.html
[UNVERIFIED: re-read before relying on it]). Alternatively append this file to /etc/zulip/settings.py inside the
container (persisted under the /data volume). Each setting cites the doc page that defines it.

Values in angle brackets are replaced from infra/.env by docs/RUNBOOK.md first-run step 5.
"""

# --- Login through Keycloak: generic OpenID Connect -------------------------------------------------------------
# NOTE: the live values are set in infra/docker-compose.yml (ZULIP_AUTH_BACKENDS, SETTING_SOCIAL_AUTH_OIDC_ENABLED_IDPS,
# SETTING_SOCIAL_AUTH_OIDC_FULL_NAME_VALIDATED); docker-zulip does not read this file. Kept in step for reference.
# https://zulip.readthedocs.io/en/latest/production/authentication-methods.html#openid-connect
# Redirect URI to register in Keycloak (done in agora-realm.json): https://chat.<DOMAIN>/complete/oidc/
AUTHENTICATION_BACKENDS = (
    "zproject.backends.GenericOpenIdConnectBackend",
    "zproject.backends.EmailAuthBackend",  # keep for the bootstrap admin; remove after first OIDC admin login
)
SOCIAL_AUTH_OIDC_ENABLED_IDPS = {
    "agora": {
        "oidc_url": "https://id.<DOMAIN>/realms/agora",
        "display_name": "Agora",  # members only ever see "Agora"
        "display_icon": None,
        "client_id": "zulip",
        # get_secret is imported at the top of /etc/zulip/settings.py; None is NOT filled in (docs/DEFECTS.md LIVE-037)
        "secret": get_secret("social_auth_oidc_secret"),  # noqa: F821  (SECRETS_social_auth_oidc_secret)
        "auto_signup": False,  # chat users are pre-created by Agora with the same e-mail
    }
}
# Trust Keycloak's verified display name instead of asking again.
# https://zulip.readthedocs.io/en/latest/production/authentication-methods.html#openid-connect
SOCIAL_AUTH_OIDC_FULL_NAME_VALIDATED = True

# --- Video calls: Agora's own Jitsi, through Agora's signed-link page -------------------------------------------
# https://zulip.readthedocs.io/en/latest/production/video-calls.html#jitsi-meet  (server-wide default URL)
# LIVE value: SETTING_JITSI_SERVER_URL in infra/docker-compose.yml (third-pass audit N7). NOT meet.<DOMAIN> directly:
# Agora's Jitsi only admits a JWT that Agora signs, and the engine cannot sign one. The call button appends a random id
# (https://app.<DOMAIN>/meet/chat/<id>); that page asks the API (meet module, kind "chat") for a short-lived signed
# join link for the signed-in member. The organization's own value is pinned to the same URL by realm_policy.py.
JITSI_SERVER_URL = "https://app.<DOMAIN>/meet/chat"
# Server-side link previews off (they make the engine fetch any URL a member posts).
INLINE_URL_EMBED_PREVIEW = False

# --- Object storage: MinIO ---------------------------------------------------------------------------------------
# https://zulip.readthedocs.io/en/latest/production/upload-backends.html#s3-backend-configuration
LOCAL_UPLOADS_DIR = None
S3_AUTH_UPLOADS_BUCKET = "zulip-uploads"
S3_AVATAR_BUCKET = "zulip-avatars"
S3_ENDPOINT_URL = "http://minio:9000"
S3_REGION = "us-east-1"
S3_KEY = None  # from SECRETS_s3_key
# NOTE: Zulip's S3 backend with a custom endpoint is documented; path-style addressing against MinIO is [UNVERIFIED].

# --- Mail ------------------------------------------------------------------------------------------------------------
# https://zulip.readthedocs.io/en/latest/production/email.html
EMAIL_HOST = "<SMTP_HOST>"
EMAIL_HOST_USER = "<SMTP_USER>"
EMAIL_PORT = 587
EMAIL_USE_TLS = True

# --- Registration policy (no self signup; accounts come via OIDC and the Agora Account module) --------------------
# https://zulip.readthedocs.io/en/latest/production/settings.html
OPEN_REALM_CREATION = False
