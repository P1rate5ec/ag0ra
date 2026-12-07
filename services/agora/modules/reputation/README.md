# reputation: ranks, Radiants, awards (and Finn)

Spec: `docs/spec/reputation.md`. Rewards **help that someone else confirmed**, never volume.

## Locked vs proposed
- **Locked (the founder, 2026-12-06), code constants in `rules.py`:** tiers Scholar, Encyclopedist, Psychohistorian,
  First Speaker, Bombadil; levels Rama, Delta-V, Baxter, Axiom, Parallax (25 steps, rank = `<tier> · <level>`);
  points "Radiants"; 1 Parsec = 1,000 Radiants; headline awards The Prime Radiant, The Vault, Seldon Crisis,
  The Whisper-Ship; mascot Finn.
- **PROPOSALS, not yet confirmed by the founder, all data in `data/rules.json`:** the 25 thresholds
  (`round5(15*(n-1)^2.3)`), which events earn how many Radiants, the anti-gaming caps (50 per pair per 30 days,
  150 per person per day), award Radiants and who may give each award (Prime Radiant 1 per group per 30 days), peer
  awards (3 per week), what rank unlocks (last 12 months), and `bombadil_requires_nod` (open question, default off).
  Edit the JSON (or point `AGORA_REPUTATION_RULES_FILE` at another file) and restart; no migration needed.
  Chronons and Vectors are also proposals (computed, shown only on the member's own page).

## Rules (code)
- **Humans only.** Agents never earn, give or hold Radiants or awards: credits to agents are dropped, help
  "confirmed" by an agent (or by the earner's own agent, `User.owner_user_id`) earns nothing, `/me` returns 403 for
  agents, `/user/{agent}` 404, awards need `require_adult_human`.
- **Nothing for sale.** No handler for any payments/escrow/purchase event; no payment code imports this module (tested).
- **No streaks.** Radiants are lifetime; rank never decays. Chronons count months, never reset.
- Blocked pairs earn nothing from each other; banned members are frozen (no new credits); groups can turn
  recognition off (`reputation_group_settings`, admin only) and then nothing is credited or awarded in that group.
- Ledger `reputation_credits` is **append-only**: an undo appends a negative row with `reverses_id`. Idempotency key
  `source_key = "<event>:<source id>"`, one live (unreversed) credit per user and key, so a re-delivered event credits
  once. `requested` keeps the amount before caps (cap excess is dropped, not queued).
- Rank-up publishes `reputation.rank_changed` and notifies once per new highest step (Finn waves).
- Privacy: `rank_visibility` public | connections | private, **default private** (spec 2.6). Others see tier,
  level, step and parsecs only (never the exact Radiants, the ledger or who gave what) and visible headline awards
  without giver ids. "Under review" (moderator flag) hides the rank. No leaderboard exists.

## Earn rules (data/rules.json, proposal)
| Event | Earner | From (pair cap) | Radiants |
|---|---|---|---:|
| `assists.accepted` | receiver_id (the helper thanked) | giver_id | 10 x weight |
| `interview.rated` good_fit=true (false later reverses) | other_id | rater_id | 5 |
| `request.accepted` | both | the other | 2 |
| `missingpiece.resolved` | helper_id | author_id | 10 |
| `referee.answered` | `referee_id` (never present: the referee is an AI) | | 5 |
| `publishing.review_submitted` | `reviewer_id` (not in payload yet) | | 8 |
| `outsidetesters.finding_accepted` | tester_id | | 10 |
| `ledger.contribution_confirmed` (not published yet; `ledger.contribution_disputed` reverses) | user_id | by | 8 |
| awards | receiver | giver | peer 5, Whisper-Ship/Vault 25, Seldon Crisis 50, Prime Radiant 100 |

## Awards
- `peer`: any adult human, 3 per rolling 7 days, capped like other credits.
- `prime_radiant`: moderator or group admin, needs `group_id`, 1 per group per 30 days. (Community vote: not built.)
- `vault`: moderators only (e.g. an Idea Vault entry that later got built; staff judge that by hand).
- `seldon_crisis`: moderator or group admin.
- `whisper_ship`: moderator or group admin; `target_id` must be help of the receiver that was accepted (a live
  `assists.accepted` or `missingpiece.resolved` credit with that source id).
- Receiver can hide any award; moderators can revoke one (its Radiants are reversed).

## Routes (/v1/reputation)
GET `/ladder` (names, thresholds, earn rules, caps, unlocks); GET `/me` (rank, recent ledger, awards, chronons,
vectors, unlocks, peer_awards_left, settings); GET `/me/export`; GET/PUT `/settings` {rank_visibility};
GET `/user/{id}` (visibility-filtered); POST `/awards`; POST `/awards/{id}/visibility` {visible};
POST `/awards/{id}/revoke` (moderator); GET/POST `/groups/{id}/recognition` (member / admin);
moderator: GET `/admin/users/{id}/credits`, POST `/admin/credits/{id}/reverse`, POST `/admin/users/{id}/review`
{value}, POST `/admin/users/{id}/bombadil-nod` {value}.

## api.py
`radiants(db, user_id) -> int`, `rank(db, user_id) -> dict` (not filtered), `visible_rank(db, user_id, viewer_id)`,
`recent_radiants(db, user_id, days=365) -> int`, `unlocks(db, user_id) -> list[str]`, `export_user_data`, `delete_user_data`.

## Events
Consumes every event named in `data/rules.json` (`earn` and `reverse`) and `user.deleted` (removes the member's
ledger rows, settings and awards received; reverses and deletes awards they gave; blanks them as `from_user_id`).
Publishes `reputation.rank_changed` {user_id, step, tier, level}, `reputation.award_given` {award_id, kind,
receiver_id, group_id}; notifications `reputation.rank_up`, `reputation.award`.

## Gaps (need other modules)
- `ledger` should publish `ledger.contribution_confirmed` {contribution_id, group_id, user_id (contributor), by}
  when another member confirms an entry.
- `publishing.review_submitted` should carry `reviewer_id` (the reviewer's own rank only; never shown to others).
- Unlocks are exposed (`api.unlocks`) but not yet enforced by requests/tickles/groups/moderation.
- "Under review" is a manual moderator flag; moderation has no account-takeover event to set it automatically.
- Finn artwork is not in the repo yet; the web page uses a text placeholder.
