# raceradar: Race Radar

Warns a group when a new preprint (v1) or another group's private work (v2) closely overlaps one of its drafts,
without showing anyone's draft. Agora stores only fingerprints: an embedding vector and SHA-256 keyword hashes,
computed on the group's own machine/server (reference code: `client.py`, `fingerprint(text)`, which uses the same
public embedder Agora uses for preprints). Draft text never reaches Agora.

## v1 preprint watch
`run_preprint_watch(db, now)` (daily): fetches `integrations.api.new_arxiv_papers(category, since)` for each
category any active fingerprint watches (since = last run, else 24 h), embeds title+abstract, scores against each
fingerprint (0.7 * cosine + 0.3 * keyword-hash overlap), and above the threshold stores a private alert (public paper
metadata only, no score) and notifies only that group's human members. No duplicate alerts per paper/fingerprint.

## v2 double-blind overlap
Groups opt a fingerprint in (`blind: true`). `run_overlap_check(db, now)` (daily, not at submission time, so a
submission gets no immediate yes/no) compares opted-in fingerprints of different groups. Above the threshold both
groups are notified in the same transaction with the same text ("an unnamed group works on something similar").
Each group admin consents or declines within 14 days; only when both consent is the other group's id and name shown.
A decline or expiry closes it with nothing revealed. Every step (detected, revealed, declined, expired) is sealed with
`seal.api.seal_hash` (hash of an audit record; owner "raceradar").

## Anti-probing
Admins only; 5 submissions per group per 24 h; at most 10 active (3 double-blind); minimum 8 keyword hashes and a
normalised vector of the embedder's dimension; no score is ever returned; overlap checks run daily, not on submit;
7-day cool-down on new double-blind fingerprints after any overlap involving the group. Every list carries the
disclaimer that "no alert" never means "you are safe".

## Remaining leakage (honest)
- The server sees the vectors and hashes. Embeddings can be partly inverted to approximate topics/words, and unsalted
  keyword hashes are open to a dictionary attack (they must be comparable with preprint words). Treat fingerprints as
  sensitive: an Agora operator or a database thief learns roughly what a group works on.
- A determined prober with several groups can still learn something over weeks, despite limits and cool-downs.
- Stronger later design: private set intersection (PSI) over keyword sets plus threshold comparison done in
  confidential computing (TEE) or secure multi-party computation, so no party, Agora included, sees raw vectors.

## Routes (`/v1/raceradar`)
- `POST /groups/{gid}/fingerprints` {vector, keyword_hashes, categories, label, blind} (group admin, human)
- `GET /groups/{gid}/fingerprints` (member; no vectors/hashes returned); `DELETE /fingerprints/{id}` (admin; forgets vector/hashes)
- `GET /groups/{gid}/alerts` (member); `GET /groups/{gid}/overlaps` (member)
- `POST /groups/{gid}/overlaps/{oid}/consent` {agree} (group admin, human)
- `POST /admin/run-daily` (staff admin)

## api.py
- `run_preprint_watch(db, now=None) -> {"checked", "alerts"}`
- `run_overlap_check(db, now=None) -> {"overlaps", "expired"}`
- `run_daily(db, now=None) -> dict`

## Events
Publishes only `notify` (raceradar.preprint / overlap / revealed). Consumes none. The daily job still needs a scheduler
entry (worker/cron owned by infra or core).
