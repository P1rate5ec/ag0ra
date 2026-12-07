# anomaly: The Anomaly Drawer

Privately log results you cannot explain; hear only when someone independent logged the same oddity.

## Privacy model
- Entries are visible only to the person who logged them or, for group entries, the owning group's members.
- **`server` mode**: the server sees the structured descriptor (system, method, conditions, expected, observed,
  magnitude, direction) because it embeds the normalised descriptor (`service.normalise`). Free text is stored but
  never used for matching.
- **`hash_only` mode**: the client submits only the embedding vector (same embedder, same dimension), >= 3 tags and
  its own sha256; the server never sees descriptor or free text. Matching then also needs a shared tag.
- Entries are sealed at creation (`seal.api.seal_hash`) so priority is provable. Deleting erases content; the seal stays.
- A match tells each owner only "Someone else has logged a similar anomaly" (notification kind `anomaly.match`, data
  = match_id and own entry_id). No content, identity or score is stored or returned. Event `anomaly.matched` carries only match_id.
- Introduction: each side consents via the route; only when both agree does `GET /matches` return an opaque per-match `handle`, the pen-name persona and their seal
  (SEC-005: `other_user_id` and `connect_request` were REMOVED from `introduction`; web/mobile clients that read
  `other_user_id` must switch). The real user id is revealed only by `POST /matches/{id}/connect-data` (both parties
  consented, else 409), the single deliberate identity reveal. **Nothing is sent**: the client POSTs the connect request.
  A decline is invisible to the other side (their match just stays pending until it expires after 60 days).

## Anti-probing
Descriptor completeness (system, method, observed + 5 of 7 fields, ~15 words), 10 entries per day, threshold
(`AGORA_ANOMALY_THRESHOLD`, default 0.8), 7-day cooldown per person after any match, one match per new entry,
independence check (different owners, no shared group, not connected or pending, no common co-author keys, not blocked;
fails closed when `requests` is missing). The create response never says whether a match was found.

## Routes (under /v1/anomaly)
`POST /entries` (human), `GET /entries`, `GET /entries/{id}`, `DELETE /entries/{id}` (human, creator only),
`GET /matches`, `POST /matches/{id}/consent` (human), `POST /matches/{id}/connect-data` (human, mutual consent), `POST /jobs/find-matches` (admin).

## api.py
`find_matches(db, now=None) -> int`, `export_user_data(db, user_id)`, `delete_user_data(db, user_id)`.
Run `find_matches` from a worker daily (not scheduled yet).

## Events
Publishes `anomaly.matched`, `anomaly.introduced` ({match_id}). Consumes `user.deleted`.

## Not done / caveats
Matching is an in-Python scan (fine for thousands, move to pgvector `nearest` later). Threshold untuned. In hash_only
mode independence still needs the creator id, so the server learns who logged *something* (never what).
