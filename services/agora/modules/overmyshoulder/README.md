# overmyshoulder (Over My Shoulder)

Stuck at the bench: name the instrument and a one-line problem; people who have used that instrument and are awake
get a high-priority ping in ranked waves; the first to accept gets a private video room (Jitsi), rear camera hinted.

## Helper registry
`PUT /helper`: free-text skills (`"Zeiss LSM 880, confocal"`) + instrument list -> normalised tags (aliases such as
FACS -> `flow-cytometry`, model tags like `zeiss-lsm-880`), languages, IANA timezone, availability windows in local
time (`[{days:[0..6 Mon=0], start:"HH:MM", end:"HH:MM"}]`, may cross midnight; evaluated with `zoneinfo`, DST-safe),
plus evidence: imported works (`integrations.api.works_for`) whose title/abstract/methods mention the instrument.
`POST /helper/on-call {minutes}`: "on call now" toggle, auto-expires (max 240 min, 0 = off).

## Dispatch
Candidates: active human helpers whose tags match the request (exact tag, or partial token overlap), who are on call
or inside a window now in their local time, share a language with the request (if languages given), are not blocked
(`moderation.api.blocked_ids`) and were not pinged before. Ranked by match, on-call bonus, paper evidence, rating,
minus no-shows. Waves of 3 every 2/5/15 min for high/normal/low urgency, at most 4 waves (a decline by everyone in a
wave sends the next one at once). `notify` kind `overmyshoulder.ping` with `data.priority="high"`.
No candidate left -> `unanswered`, requester notified, fallbacks offered. Rate limit 5 requests/hour.

## Session
`jitsi.py`: unguessable room `oms-<24 random url-safe chars>` on `settings.jitsi_base_url`. If
`AGORA_JITSI_APP_ID` and `AGORA_JITSI_APP_SECRET` are set, a per-user HS256 JWT (aud `jitsi`, iss app id, sub Jitsi
host, room, 90 min expiry, moderator = requester, `features.recording`) is minted and appended as `?jwt=`.
Recording is off unless both sides consent (`POST /requests/{id}/recording-consent`). Session payload:
`{provider, room, url, jwt, jwt_expires_minutes, camera_hint: "rear", recording_allowed, role, notices, instrument, problem}`.
LiveKit later: replace `room_for` with a LiveKit access-token minter returning the same shape.

Notices (`GET /notices`, also in every request/session): no patient data on camera; unpublished results shared at
your own choice; recording off by default; peer help, not a certified service engineer.

## Routes (`/v1/overmyshoulder`)
| Method | Path | Who |
|---|---|---|
| GET | `/notices` | anyone |
| PUT/GET/DELETE | `/helper` | me (PUT/DELETE human) |
| POST | `/helper/on-call` `{minutes}` | me, human |
| POST | `/requests` `{instrument, problem, urgency, languages}` | human |
| GET | `/requests/mine`, `/pings` | me |
| GET | `/requests/{id}` | requester, helper, pinged helpers (no requester id); others 404 |
| POST | `/requests/{id}/accept` / `/decline` | pinged helper (accept: human; first wins, 409 after) |
| GET | `/requests/{id}/session` | requester or matched helper |
| POST | `/requests/{id}/recording-consent` `{consent}` | requester or helper |
| POST | `/requests/{id}/complete` | requester or helper |
| POST | `/requests/{id}/no-show` | requester: helper never joined -> counted, next wave |
| POST | `/requests/{id}/cancel` | requester |
| POST | `/requests/{id}/rate` `{stars, note, give_assist}` | both sides once, after completion; requester may give an assist |
| GET | `/requests/{id}/fallbacks` | requester: payloads for Second Opinion and Missing Piece |
| POST | `/requests/{id}/fallback/secondopinion` | requester: one-tap conversion via `secondopinion.api.escalate` |

## `api.py`
- `request_help(db, requester_id, instrument, problem, urgency="normal", languages=None) -> dict`
- `status(db, request_id) -> dict` (no permission check), `advance_due(db, now=None) -> int` (worker: next waves)
- `request_view(req, viewer_id=None)`, `helper_view(helper)`, `export_user_data(db, user_id)`, `delete_user_data(db, user_id)`

## Events
Publishes `overmyshoulder.requested|matched|unanswered|completed|no_show|cancelled` `{request_id, requester_id,
helper_id, actor_id, state}`; notify kinds `overmyshoulder.ping|matched|unanswered`. Consumes `user.deleted`.

## Not done / stubbed
The "AI look at a photo first" step and photo upload; overnight post; join detection (no-show is reported by the
requester); `advance_due` runs via `PERIODIC_JOBS` (30 s) and on reads; Missing Piece conversion returns the payload
only (missingpiece.api has no create function); LiveKit; Jitsi JWT needs the Jitsi server configured for token auth.
