# requests

Connect requests, connections, intro interviews (pair and group) and private fit ratings. All routes are human-only (`require_human`), under `/v1/requests`.

## Routes
- `POST /` {to_user_id, note, proposed_time?}: refused if self, agent target, blocked either way (moderation.api, lazy), already connected, duplicate pending (either direction), note rejected by `check_text`, or daily cap (429).
- `GET /incoming?folder=inbox|filtered` (default inbox; items carry `folder`), `GET /outgoing`: pending requests. The sender never learns the folder.
- `POST /` also runs `moderation.api.can_request` (lazily, `gate.py`) after the duplicate checks: refusals are 403 with a neutral message ("This member only accepts requests from people they share a group with." for both the younger-member rule and a `groups` preference, so it never hints at age); filtered requests are stored with `folder="filtered"` and send no notification. New column `folder` (migration 31726e50a1c8).
- `POST /{id}/accept|decline` (recipient only), `POST /{id}/withdraw` (sender only). Others get 404.
- On accept: Connection row, Zulip DM via `open_dm` with 3-5 starter questions (from `profile.api.get_profile`, generic fallback) and Jitsi link `{jitsi_base_url}/agora-<token>`, Interview row, `request.accepted`, notifications.
- `POST /interviews/{id}/rate` {good_fit, note?}: private upsert; response never reveals the other side. Participants only (404 otherwise).
- Group interviews: `POST /group-interviews` {group_id, newcomer_id} (group admin; creates a `kind="interview"` group), `GET /group-interviews/{id}/ratings` (admin; counts only), `POST /group-interviews/{id}/decide` {admit} (admin; admit adds newcomer to the real group). Members rate; newcomer does not.
- `GET /interviews`: my interviews (pair and group): id, kind, conversation_id, jitsi_url, created_at, rate_due_at, other_user_id/other_display_name (pair), my_rating_done, my_rating_due. Never the other side's rating; non-participants see nothing.
- `POST /{id}/decline` takes an optional body {note (max 300, moderated lazily via `check_text`), share_note=false}. `GET /{id}` (participants only, else 404) shows `decline_note` to the requester only if share_note was true; the decliner always sees their own. New columns `decline_note`, `decline_note_shared` on `requests_requests` (no migration exists yet; tables come from metadata create_all).
- `GET /connections` returns user ids as before; `?detail=true` returns [{user_id, display_name, conversation_id}] (the DM of the accepting request, null if none).
- `GET /connections`, `DELETE /connections/{user_id}`, `POST /connections/{user_id}/follow` (social bridge follow, connections only).

## api.py
`are_connected(db, a, b) -> bool`, `connections_of(db, user_id) -> list[str]`, `has_pending(db, a, b) -> bool`, `export_user_data(db, user_id) -> dict`.
Job: `service.due_ratings(db, now) -> int` reminds participants who have not rated once the interview is past due (call from a scheduler).

## Events
Publishes `request.created`, `request.accepted` {request_id, from_user_id, to_user_id, conversation_id}, `interview.rated` {rater_id, other_id, good_fit}, plus `notify` via core.
Consumes `user.deleted` {user_id} and `moderation.blocked` {blocker_id, blocked_id} (drop connection, withdraw pending).

## Config (env, not in core Settings)
`AGORA_REQUESTS_DAILY_CAP` (default 20), `AGORA_REQUESTS_RATING_DELAY_HOURS` (default 24).

## Stubbed / not done
Nothing schedules `due_ratings` yet. `user.deleted` handler also deletes ratings the user gave or received.
