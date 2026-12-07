# missingpiece

Reverse matching (problem first), Opportunity team-builder and Replicate This.

## Missing Piece
A human posts a blocker (title, description, skills, field, offers: coauthorship|paid|acknowledgement|skill_swap,
visibility `targeted` (default, never listed) or `board`). Text goes through `moderation.api.check_text` (lazy).
Candidates come from `matching.api.search_people` (lazy; falls back to embedding search over `profile.api.profile_text`),
excluding author, blocked users, opted-out users, already-pinged users. Top N (default 5) are pinged with
`notify(kind="missingpiece.ping")`; each person gets at most 3 pings per rolling 7 days. `api.widen_due(db, now)`
(call from a scheduler) pings the next batch after 72h without a "can help", max 4 waves.

Routes (`/v1/missingpiece`): `POST /requests`, `GET /requests/mine`, `GET /requests/{id}`, `GET /board`, `GET /inbox`,
`POST /requests/{id}/respond` {response: help|decline, note}, `POST /requests/{id}/refer` {user_id},
`GET /requests/{id}/helpers`, `GET /requests/{id}/helpers/{uid}/connect` (returns data for the client to call the
requests API; nothing is sent), `POST /requests/{id}/helpers/{uid}/invite` {group_id} (group admin), `POST /requests/{id}/close`
{helper_id?, note}, `GET|PUT /settings` {pings_enabled}.
Opportunities: `POST|GET /opportunities`, `GET /opportunities/{id}/matches`, `POST /opportunities/{id}/team`
{user_ids, name} (creates a group with the creator; invitees are added only when they accept),
`GET /team-invites`, `POST /team-invites/{id}/answer` {accept}.
Replication: `POST|GET /replications`, `GET /replications/{id}`, `POST /replications/{id}/results`
{outcome: replicated|partially|not_replicated, report, artifact_hashes (sha256 hex)}, `POST /replications/results/{rid}/respond`,
`POST /replications/{id}/close`. Badge `reproducible` when K (default 2) distinct non-owner users report `replicated`.

## api.py
- `badges_for(db, subject_kind, subject_id) -> list[str]` (kind: post|paper|registry)
- `widen_due(db, now=None) -> int`
- `export_user_data(db, user_id) -> dict`, `delete_user_data(db, user_id)`

## Events
Publishes `missingpiece.resolved` {request_id, author_id, helper_id}. Consumes `user.deleted` (deletes the user's data).
Notification kinds: `missingpiece.ping|helper|invited|team_invite|replication_result|replication_response`.

## Stubbed / notes
Agents cannot post, respond or submit (require_human). Paid offers are only a label; escrow is a later module.
Scheduler for `widen_due` is not wired. Not legal advice; co-authorship offers are not agreements.
