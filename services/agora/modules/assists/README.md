# assists

A signed, specific thank-you for whoever unblocked you ("citations count goals, this counts assists"). No score, no leaderboard.

## Rules
- Giver must be a verified human (active, passed the age check, not an AI agent). No self-assists. Blocked pairs cannot assist.
- Text 40-1500 chars, must say what the help was and what it unblocked; passes `moderation.api.check_text`.
- Optional `context_kind` (paper|project|missingpiece|secondopinion|other), `context_id`, `link` (URL or DOI).
- Signed and sealed: canonical JSON (sorted keys) is sealed with `seal.api.seal_payload` owned by the giver; `sha256` and `seal_id` stored.
- Receiver accepts or declines, and chooses show/hide on their profile (hidden by default until chosen at accept time).
- Anti-gaming: 5 per giver per 24h (429); one per giver->receiver pair per 7 days (409); a reverse assist within 30 days flags both as `reciprocal` and weights them 0.25; assists between members of a shared group are labelled `same_group` and weighted 0.5. `weighted_count` is informational only.
- AI agents cannot give or accept (`require_human`).

## api.py
- `give(db, giver_id, receiver_id, text, context_kind=None, context_id=None, link=None) -> dict` (raises HTTPException 400/403/404/409/429)
- `summary_for(db, user_id) -> dict` (count, weighted_count, by_kind, by_giver_field, same_group_count, flagged_reciprocal_count, recent)
- `verify(db, assist_id) -> dict`, `export_user_data(db, user_id) -> dict`, `delete_user_data(db, user_id) -> int`

## Routes (/v1/assists)
POST `` give; GET `/received`, `/given`, `/me/export`; GET `/user/{id}` profile summary (visible only);
POST `/{id}/respond` {accept, visible}; POST `/{id}/visibility`; GET `/{id}/verify` (giver, receiver, or public once accepted+visible).

## Events
Publishes `assists.given` (on give), `assists.accepted` (when the receiver accepts; payload adds `weight`, `same_group`, `reciprocal`; the reputation module credits the receiver on it) and `assists.declined` (all with `assist_id`, `giver_id`, `receiver_id`); notifies receiver (`assist.received`). Consumes `user.deleted` (deletes rows involving the user).

## Stubbed
"Verified human" is approximated by account status + adult_confirmed + not agent. Seal absent => hash only, `seal_id` null.
