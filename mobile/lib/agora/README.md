# Agora layer of the mobile app (`lib/agora/`)

One Flutter app for iPhone and Android: Zulip's Flutter app (forked, see `../../UPSTREAM.md`) plus Agora screens.
All Agora code lives here and in `test/agora/`; upstream files are touched only as listed in `UPSTREAM.md`.

Status (2026-12-05, wave 2): compiles, `flutter analyze` clean for the whole project, 61 Agora tests pass
(Flutter `main` at the commit pinned in `pubspec.yaml`). Never run on a device or simulator, and never pointed
at a live backend, Keycloak, Zulip, Mastodon, APNs or FCM; all tests use fakes.

## Layout

| Path | What |
|---|---|
| `app.dart` | `AgoraApp` (root, wired from `lib/main.dart`) and `AgoraGate` (one-time age check + onboarding until complete, then the shell) |
| `shell.dart` | `AgoraShell`: bottom navigation Home / Discover / Chats / Notifications / Profile. Chats hosts Zulip's unmodified `ZulipApp`; tabs are kept alive in an `IndexedStack` |
| `config.dart` | `AgoraConfig.fromEnvironment()` from `--dart-define`s |
| `theme.dart` | `AgoraBrand`: name and placeholder palette (no store ids or icons changed) |
| `auth/token_provider.dart` | `TokenProvider`, `DevTokenProvider`, `KeycloakTokenProvider` (refresh grant + code exchange) |
| `api/json_http.dart` | `JsonHttp` (bearer auth, one retry after 401, `AgoraApiException`), tolerant JSON readers |
| `api/agora_models.dart`, `api/agora_client.dart` | Typed models and `AgoraClient` for our FastAPI services |
| `api/mastodon.dart` | `MastodonClient` + models, written from docs.joinmastodon.org (not from Mastodon's GPL apps) |
| `notifications_merge.dart` | `mergeNotifications()`: our list + Mastodon's, newest first |
| `services.dart` | `AgoraServices` (clients) and the `AgoraScope` inherited widget |
| `screens/` | `home_feed.dart` (Report/Block on every post), `discover.dart`, `requests.dart` (incoming/sent/interviews, Jitsi, open chat, private fit rating), `notifications.dart`, `profile.dart` (Block/Report, Assists), `onboarding.dart`, `groups.dart` (list, members, AI policy, bots, assistant ask/summarise, Second Opinion), `settings.dart` (visibility per field, AI opt-in, notification prefs, export, delete account, sign out), `policy.dart` (community rules + safety contact, App Store 1.2), `about.dart` (Apache 2.0 Zulip notice, licenses) |
| `auth/` | `token_provider.dart`, `oidc_browser.dart` (flutter_appauth), `token_store.dart` (flutter_secure_storage), `sign_in_screen.dart`; see `auth/README.md` for how Zulip and Mastodon sessions follow from the same login |
| `push/` | `PushService` (device registration, taps -> tab); see `push/README.md` for how Zulip's push path is replaced by our relay |
| `api/mvp_models.dart` | Interview, GroupMember, GroupBot, AssistantAnswer, ModerationPolicy, AgentSettings, NotificationPrefs |
| `features/` | `features_client.dart` (typed client for overmyshoulder, secondopinion, missingpiece, matching/collision, assists, frontdesk, coldread, vault), `features_hub.dart` (Tools screen: Collision card, Over My Shoulder, Second Opinion, Missing Piece, Cold Read with 60 s timer, Front Desk answers, AssistsBadge), `vault_screen.dart` |
| `vault/` | `vault_crypto.dart` (`agora-vault/v1`: X25519 + HKDF-SHA256 + AES-256-GCM with the `cryptography` package, byte-exact against `test/agora/fixtures/vault_v1.json` from the Python reference), `vault_keys.dart` (identity seed in secure storage) |
| `widgets/safety_menu.dart` | `SafetyMenu`, `reportContent`, `confirmBlock` |
| `widgets/loader.dart` | Future loader with retry and pull-to-refresh |

## Tabs (spec: "How the apps deliver it as one experience")

| Tab | Backend | Screen |
|---|---|---|
| Home | Our `GET /v1/feed/home` (Agora filters blocks, mutes and muted words; never the engine timeline directly, audit N18); new posts via `POST /v1/feed/posts`; reply, favourite, boost on Mastodon with the member's feed token; block of an Agora member via `POST /v1/moderation/blocks/{id}`; "Discuss" calls `POST /v1/feed/posts/{id}/discuss`; not connected: `POST /v1/account/feed/link` | `HomeFeedScreen` |
| Discover | Our API: suggestion cards (swipe right = save, left = skip, Connect = request with a note, "why you match", shared methods/topics, cross-field badge); Requests sub-tab (accept/decline/withdraw) | `DiscoverScreen`, `RequestsScreen` |
| Chats | Zulip API, via Zulip's own UI | `ZulipApp` (upstream) |
| Notifications | Our `GET /v1/notifications` (server-merged); if it has no Mastodon rows, Mastodon's `GET /api/v1/notifications` is merged client-side | `NotificationsScreen` |
| Profile | Our API: own profile view/edit; other people's profiles with Block and Report | `ProfileScreen`, `EditProfileScreen` |

App bar on Agora tabs: Groups, Tools (phone-first features), Settings.

## Running

```sh
flutter run --dart-define=AGORA_API_URL=http://10.0.2.2:8000 \
  --dart-define=AGORA_MASTODON_URL=http://10.0.2.2:3000 \
  --dart-define=AGORA_AUTH_MODE=dev --dart-define=AGORA_DEV_TOKEN=<dev token>
```
`AGORA_AUTH_MODE=oidc` plus `AGORA_OIDC_ISSUER` / `AGORA_OIDC_CLIENT_ID` selects Keycloak. Zulip login inside the
Chats tab is still Zulip's own flow (server URL + auth); pointing it at Keycloak is Zulip-server config.

Tests: `flutter test test/agora` (from `mobile/`). Analyzer: `flutter analyze lib/agora test/agora`.

## Agora API routes used (all under `/v1`, read from `services/agora/modules/*/router.py` on 2026-12-05)

- account: `GET /account/me`, `POST /account/confirm-age`, `POST /account/export`, `DELETE /account/me`
- profile: `GET /profile/taxonomy`, `GET|PATCH /profile/me`, `GET|PUT /profile/onboarding`, `GET /profile/{user_id}`
- matching: `GET /matching/suggestions?limit=`, `POST /matching/suggestions/{id}/save|skip`, `GET /matching/saved`
- requests: `POST /requests`, `GET /requests/incoming|outgoing|connections`, `POST /requests/{id}/accept|decline|withdraw`,
  `POST /requests/interviews/{id}/rate`
- notifications: `GET /notifications`, `GET /notifications/unread-count`, `POST /notifications/read-all`,
  `POST /notifications/{id}/read`, `POST /notifications/devices`
- groups: `GET|POST /groups`, `GET /groups/{id}`, `POST /groups/{id}/leave`, `GET /groups/invites/mine`,
  `POST /groups/invites/{id}/accept|decline`
- moderation: `POST|DELETE /moderation/blocks/{user_id}`, `POST /moderation/reports`
- feed: `POST /feed/follow/{user_id}`, `POST /feed/posts/{status_id}/discuss`
- wave 2: `DELETE /requests/connections/{id}`; `GET|PUT /notifications/preferences`, `DELETE /notifications/devices?token=`;
  `GET /groups/{id}/members`, `PUT /groups/{id}/ai-policy`; `GET /bots/groups/{id}`; `POST /agents/groups/{id}/ask`
  (summarise = text `summarize`), `GET|PUT /agents/settings`; `GET /moderation/policy`, `GET /moderation/blocks`;
  `overmyshoulder`: `POST /requests`, `GET /requests/mine`, `GET /pings`, `POST /helper/on-call`,
  `POST /requests/{id}/accept|decline`, `GET /requests/{id}/session`; `secondopinion`: `POST /escalations`, `GET /inbox`;
  `missingpiece`: `GET /inbox`, `POST /requests/{id}/respond`; `matching`: `GET /collision/current`, `POST /collision/opt-in|opt-out`;
  `assists`: `GET /user/{id}`; `frontdesk`: `GET /desks/mine`, `GET /desks/{id}/questions`, `POST /desks/{id}/questions/{qid}/answer`;
  `coldread`: `GET /invitations`, `POST /reads/{id}/open|answer`; `vault`: `PUT /keys/me`, `POST|GET /entries`, `GET /entries/{id}`

## Stubbed / open (`// TODO(reconcile)` in code)

- Never run on a device; never against live Keycloak/Zulip/Mastodon/APNs/FCM.
- Mastodon token: `MastodonTokenProvider` (OAuth app registration + browser code flow) is built and fake-tested;
  never run against a live Mastodon. Dev mode still sends the dev token to Mastodon.
- Push needs Agora's own Firebase project and APNs key, passed with `--dart-define`s (`lib/firebase_options.dart`); without them the app runs without push. See `push/README.md`.
- Decline-with-note: the requests router takes no note on accept/decline, so the phone sends none.
- Interviews: there is no "list my interviews" route; interviews returned by accept are remembered on the device
  (`InterviewMemory`), so a second device or a reinstall loses the "Rate fit" reminder (server-side notification still arrives).
- Requests list resolves names with one `GET /profile/{id}` per row (cached).
- Vault: sharing and share-opening (watermark view) are not on mobile yet; one identity key per user (a new device
  creates a new key and cannot read older entries). Needs external security review.
- Second Opinion: claiming/answering and paid steps are web-only; Over My Shoulder rating/recording consent not on mobile.
- Workspaces and payments: view-only notice only (purchases on the web by design).
- Onboarding goal/career-stage options are hardcoded; should come from `/profile/taxonomy`.
- Nested `MaterialApp` (Agora root + `ZulipApp` in Chats): "Open the chat" switches to Chats but does not open
  the specific DM (needs an upstream hook into Zulip's navigator).
- Launcher icons, splash and store ids are still Zulip's (see `../../UPSTREAM.md`).
- Icons: Agora-owned screens use `widgets/agora_glyph.dart` (a kanji from `glyphs.dart`, generated from
  `infra/branding/glyphs.json`) for navigation destinations and list leadings; action buttons (reply, boost, close...)
  keep Material icons. Upstream Zulip screens are untouched. No CJK font is bundled (system fallback).

## Sign-out and shared phones (audit N6, review R1/R2/R6)
`auth/device_wipe.dart`. Sign out asks first, then unregisters push and deletes the platform token, logs out every
chat (Zulip) account, revokes the feed token, deletes secure-storage keys (remembered calls, ...), clears image and
feature caches, then drops the Agora tokens. The vault private seed is never backed up by the phone, so it is kept
under an owner-scoped key (`agora.vault.x25519_seed.<user id>`) together with the owner marker `agora.device.owner`;
the confirmation explains this and offers "Also remove my vault key from this phone". Sign out everywhere (lost or
stolen device elsewhere) first calls `POST /v1/security/sign-out-everywhere`, asks the same question and warns that
without a copy elsewhere entries locked to the key cannot be opened again. Delete account removes everything.
At each sign-in the gate compares `agora.device.owner` with `GET /v1/account/me`: another member's data is wiped
before anything is shown (including the previous owner's vault seed); with no marker (fresh install, or an upgrade
from a version before the marker) the member is recorded as owner and nothing is wiped. A seed under the old
unscoped key is moved under the owner's key. After "Sign in again" (vault key replacement) the app checks that the
same member came back; a different member is signed out at once and the pending replacement is dropped.

## Launch features
`features/launch_features.dart` reads `GET /v1/features`; non-core tools (Tools screen, group assistant, Second
Opinion, bots, assists) show only when enabled. Missing endpoint or any error: core only.
It is the ONE feature-switch client (the gating lane's `FeaturesClient.enabledModules` was folded into it): it parses the
server's `{"modules": {name: channel}, "staff": bool}` answer and exposes `isOn`/`anyOn`, `channels`, `labelOf`
(Labs / Alpha / Beta chip on Tools tiles; none for core and ga) and `staff`. `AgoraScope.of(context).launchFeatures`
is a `ChangeNotifier`: wrap UI in a `ListenableBuilder`.
