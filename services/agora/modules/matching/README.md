# matching

Research matching for Agora: a fingerprint per person, ranked suggestion cards with a data-only "why you match"
line, a cross-field boost, outcome logging with a small deterministic learner, and Collision of the Week.

## Fingerprint (`fingerprint.py`, table `matching_fingerprints`)
Built from `profile.api.profile_text` (private fields already left out by profile) plus title/abstract of up to
30 works from `integrations.api.works_for`, embedded with `agora.core.embeddings.embed_one` (`EmbeddingType` column).
Structured labels stored alongside: `fields` (profile fields + OpenAlex topic `field`s), `topics` (profile topics +
OpenAlex topic names), `methods`, `keywords` (top tokens), `coauthors` (work `coauthor_keys` minus the member's own keys:
`integrations.api.own_author_keys` + sign-in ORCID iD, and for works carrying none of those the keys on every one of them,
see `fingerprint.own_keys`), `needs` (tokens of open questions), `goals`, `languages`, `career_stage`. Agents,
banned/deleted and unknown users get no fingerprint. Rebuilt on `profile.updated`, `integrations.synced`,
`integrations.removed`, on first suggestions request, and via `api.refresh_fingerprint`.

**Unverified works rule (H1):** a work with `unverified` not exactly `False` (identity claims, typed DOIs, every source
other than ORCID/OpenAlex with the signed-in iD; `deps.works_for` fails closed on a missing flag) feeds the member's
VECTOR only, so a newcomer with a claim still gets suggestions. It never contributes `coauthors` (no "you share N
co-authors", no co-author score feature), `topics`, `fields` or `keywords`, which reach other members as statements of fact
(why lines, cards, Collision bridges). INDEX_VERSION 4 rebuilds older fingerprints (`reindex_stale`).

## Ranking (`ranking.py`)
Candidates: `agora.core.db.nearest` over fingerprints, then hard rules: not self, not blocked either way
(`moderation.api.blocked_ids` + `is_blocked`), not connected (`requests.api.connections_of`) or pending
(`requests.api.has_pending`, both directions), active human users, compatible goals (same goal, or mentor<->mentee),
a shared language (when both list languages), not already skipped or saved. Retrieval starts with
`limit*5+10` nearest and, when the per-pair rules leave fewer than `limit`, fetches the next nearest batch (excluding
everyone already looked at) up to `service.MAX_POOL` (500) candidates, so filtered people cannot starve the list.

    score = w.sim*sim + w.cross*sim*cross + w.methods*m + w.topics*t + w.coauthors*c + w.complement*k

`cross` = 1 - Jaccard(field labels) when both have fields. It is multiplied by `sim`, so it only rewards pairs whose
work is actually similar. Shared counts are capped (methods/topics/coauthors at 3, complement at 2).
Defaults in `ranking.DEFAULT_WEIGHTS` (cross = 0.6).

"Why you match": built only from stored data, in this order: shared methods, shared co-author count, shared topics,
complementary skills (their method appears in your open questions), the field bridge; fallback is shared keywords or
"Similar research profile". The other person's methods/topics/fields are named only if
`profile.api.visible_profile(other, viewer)` shows them; the shared co-author count is named only when the viewer may
see something of the other person (it still counts in the score).

### Learner
Every outcome is stored in `matching_outcomes` with a snapshot of the pair features. Labels: save +1,
request_sent +1, request_accepted +2, fit_good +3, skip -1, fit_bad -3. For each feature f:
`w_f = default_f * clip(1 + LR * sum(label*(x_f - mean_f)) / sum(|label|), 0.25, 3.0)`.
Defaults are used until 20 outcomes exist; retrained every 10 outcomes (`ranking.maybe_retrain`), stored in
`matching_weights` (key "global"). Pure function: `ranking.learn_weights(list[(kind, features)])`.

Younger members (`moderation.api.teen_pair_allowed`): suggestions and Collision of the Week skip adult/younger-member pairs
that share no group. `search_people(..., viewer_id=)` hides younger members from adults without a shared group; with no
`viewer_id` younger members are left out (protective default for older callers).

## Routes (under `/v1/matching`)
- `GET /suggestions?limit=10` -> `{items: [{user_id, display_name, score, why, headline (visible career stage + fields), fields, cross_field, shared_methods, shared_topics}]}`
  (AI agents get an empty list)
- `POST /suggestions/{user_id}/save` | `/skip` (humans only; 400 self, 404 unknown/blocked)
- `GET /saved` -> `{items: [{user_id, display_name, saved_at, why, headline, fields}]}` (blocked people hidden)
- `POST /collision/opt-in` | `/collision/opt-out` (humans only) -> `{opted_in}`
- `GET /collision/current` -> `{opted_in, collision: {week, user_id, display_name, bridge, score} | null}`

## Collision of the Week (`collision.py`)
`run_weekly_collisions(db, now) -> list[Collision]`: among opted-in active humans, pairs with disjoint field labels
and similarity >= 0.08, not blocked/connected/pending, rule-compatible; greedy by score; each person at most one per
ISO week; a pair never repeats (`pair_key` unique). Stores rows in `matching_collisions`, notifies both via
`agora.core.notify` (kind `matching.collision`) with a perspective-specific, visibility-filtered bridge line.
Scheduling is not wired here: a worker/cron should call it weekly (e.g. Monday 09:00 UTC).

## `api.py`
- `refresh_fingerprint(db, user_id) -> None`
- `fingerprint_vector(db, user_id) -> list[float] | None`
- `similarity(db, a, b) -> float` (cosine, 0.0 if either missing)
- `search_people(db, text, exclude_user_ids=(), limit=20, viewer_id=None) -> list[{user_id, score, why}]` (active humans only;
  callers must still apply their own block checks for the asker)
- `fields_of(db, user_id) -> set[str]` (lower-cased labels)
- `export_user_data(db, user_id) -> dict`, `delete_user_data(db, user_id)`

## Events
Consumed: `profile.updated`, `integrations.synced`, `integrations.removed` {user_id}; `user.deleted` {user_id} (deletes everything incl.
rows where the person is the other side); `interview.rated` {rater_id, other_id, good_fit};
`request.created` / `request.sent` {from_user_id, to_user_id}; `request.accepted` {from_user_id, to_user_id}
(recorded as the accepter's outcome).
Published: `matching.fingerprint_updated` {user_id}, `matching.collision_created` {user_a, user_b, week}, `notify`.

## Not done / stubbed
- Career stage and availability are stored but not used as hard rules yet.
- Cold start: people with no profile text and no works get no suggestions (empty list); no popularity backfill.
- Mastodon follows/likes do not feed matching yet. pgvector path is untested (SQLite in tests).

## Privacy (third-pass audit N4, 2026-12-07)
- The fingerprint uses only fields the member lets matching use (`profile.api.matchable_profile`: every field not marked
  private); no fallback to the raw profile. A member who marked every research field private (`hidden_from_matching`) gets
  no vectors and no labels: never suggested, never found by meaning.
- `public_vector`: embedding of what a signed-out stranger may see (`profile.api.public_profile_text`; no works).
  `search_people(..., viewer_id=, basis=)`: with a viewer the default basis is "public" (typed queries can never confirm
  a hidden field); "matching" (the full fingerprint) is for queries built from the asker's own profile (feed suggestions,
  personal-agent suggestions). Without a viewer the default stays "matching" (system callers; `why` uses the public view).
- `why`, `shared_methods`, `shared_topics`, `fields`, `cross_field`, Collision bridge lines (stored and shown) name only
  what `profile.api.visible_profile(other, viewer)` shows; unknown visibility names nothing (fail closed).
- Re-indexed on every `profile.updated` (visibility changes included). `index_version` + job `matching.reindex_stale`
  (every 10 min, 200 rows) rebuild rows made before this change.

## Measuring match quality
The held-out co-author evaluation harness lives in `evaluation/` (never mounted as routes). See `docs/matching-evaluation.md`. Matching quality has not been measured on real data yet.
