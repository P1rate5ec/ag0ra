# Sign-in on the phone (`lib/agora/auth/`)

## What is built (compiles, unit and widget tested with fakes; never run on a device or against a live Keycloak)

- `KeycloakTokenProvider` for the public client **`agora-mobile`** (`infra/keycloak/agora-realm.json`: public,
  standard flow, PKCE `S256`, redirect `org.agora.app:/oauth2redirect`, no direct grants).
  - `signIn()`: authorization code + PKCE in the system browser through `OidcBrowser`. Real implementation
    `AppAuthBrowser` uses **flutter_appauth 13.2** (AppAuth-iOS `ASWebAuthenticationSession`, AppAuth-Android
    Custom Tabs), discovery from `<issuer>/.well-known/openid-configuration`, scopes `openid profile email`
    (the realm adds `roles`, `orcid`, `agora-api-audience` as default client scopes).
  - Tokens (access, refresh, id token, absolute expiry) are saved with **flutter_secure_storage 11.2**
    (`SecureTokenStore`: iOS Keychain `first_unlock_this_device`, Android Keystore-backed storage) and restored at launch.
  - `refresh()`: refresh grant over HTTP 30 s before expiry or after a 401 (one refresh at a time; the old refresh
    token is kept if Keycloak omits a new one). A failed refresh signs out.
  - `signOut()`: clears storage, notifies the gate (back to the sign-in screen), then RP-initiated logout in the
    browser (`endSession` with the id token). Settings unregisters the push token first.
- `SignInScreen` + `AgoraGate`: Keycloak mode shows sign-in when there is no saved session; dev mode
  (`AGORA_AUTH_MODE=dev`) keeps the fixed token.
- **The same Keycloak access token is the bearer for the Agora API** (`JsonHttp`).

## Zulip and Mastodon sessions from the same login

Both servers are configured (infra, not the app) to use the same Keycloak realm, so the user never types a second
password; but each server issues **its own** credential, which the app must hold separately.

| Backend | How the phone gets its credential | Status |
|---|---|---|
| Agora API | The Keycloak access token itself (audience `agora-api` via the `agora-api-audience` scope). | Built |
| Zulip (Chats tab) | Zulip's own Flutter login, unmodified: the user picks the Agora Zulip server, chooses the **"Log in with Agora"** (Keycloak OIDC, Zulip's `SOCIAL_AUTH_OIDC` backend, client `zulip`) button; Zulip's web-auth flow (`lib/widgets/login.dart`, `zulip://login` redirect with an OTP-encrypted API key) returns a Zulip API key, which Zulip's own code stores in its database. Because Keycloak already has a browser session from the Agora sign-in, this is a single tap with no password. | Works as upstream; NOT run. TODO: skip the server-picker by pre-filling the Agora Zulip URL (needs a small upstream hook) |
| Zulip, alternative | `POST /api/v1/fetch_api_key` needs the user's Zulip password, which OIDC users do not have; an Agora endpoint that returns the provisioned bot/user API key would remove the second tap but means our server holds user API keys. Not chosen. | Not built (decision for the founder) |
| Mastodon (Home feed) | `MastodonTokenProvider`: registers the app once (`POST /api/v1/apps`, scopes `read write follow push`, redirect `org.agora.app:/mastodon`, client id/secret kept in secure storage), then authorization code in the browser at `<mastodon>/oauth/authorize` via flutter_appauth with explicit endpoints; Mastodon is configured with `OIDC_ENABLED=true` against Keycloak (client `mastodon`), so its login page is one tap. Token stored with `SecureTokenStore`; revoked at `/oauth/revoke` on sign-out. Home shows "Connect feed" until a token exists. | Built and tested with fakes (Keycloak mode only; dev mode reuses the dev token). NOT run against a live Mastodon; the redirect must be allowed by the app registration (it is sent at registration) and Android must accept the `org.agora.app` scheme for both paths (same scheme, different path: OK for AppAuth). |

## Platform setup already done / still needed

- Android: `manifestPlaceholders["appAuthRedirectScheme"] = "org.agora.app"` (in `android/app/build.gradle.kts`, listed in UPSTREAM.md).
- iOS: `ASWebAuthenticationSession` does not need a URL-scheme entry. Keychain sharing / access groups are not configured.
- The redirect scheme `org.agora.app` must match the final bundle/application id once the founder chooses it.
