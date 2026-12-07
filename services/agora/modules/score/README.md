# score: Score (formerly "the Exam Room")

A model owner's group and a private-data owner's group meet on **Neutral Ground**. Only an agreed score sheet
comes out, both sign it, and the room is wiped. Cheap first version per locked-ideas: a plain third server,
open-weight models only, fixed score-sheet templates.

## Flow
1. `POST /v1/score/proposals` (human member of either party): metrics, **score-sheet schema** (1..12 numeric
   fields `{name, min, max, decimals<=3}`; no text fields exist), visibility (`parties` | `public`), optional price.
2. Each party's group admin approves (`/approve`, human). On the second approval: run cap check, optional sandbox
   escrow deal (model group pays data side's approver, condition `both_sign_off`), then
   `neutralground.api.open_session` (model side) + `accept_session` (data side) -> `open`.
3. Each side seals its manifest (`/manifest` -> `neutralground.api.submit_manifest`, hash-only `{name, sha256}`).
3b. Each side uploads the listed files (`/inputs?group_id=&name=`, raw body; forwarded to
   `neutralground.api.stage_input`, which checks the sealed hash): the model side's scoring entrypoint
   (`score.py`, `AGORA_SCORE_ENTRYPOINT`) lands read-only at `/in/a`, the data side's files at `/in/b`.
4. `/run` (admin): the `Scorer` produces the raw sheet inside the ground. Two scorers:
   - `FakeScorer` (default with the fake provider): scripted values; the control plane validates the sheet
     (exactly the agreed fields, numbers only, in range, rounded to the agreed precision, <=1 KB) and queues it with
     `request_export` by hash.
   - `GroundScorer` (default when `AGORA_NEUTRALGROUND_PROVIDER=container`, or `AGORA_SCORE_SCORER=ground`): a real
     run through `neutralground.api.run_job` in the session's sealed container (no network, read-only inputs,
     non-root, limits). `ground_job.py` runs `python -I /in/a/score.py /in/b`, reads one JSON object from its stdout,
     validates it against the schema **inside the container**, empties `/out` and writes only `sheet.json`. The run
     must produce exactly that file; it is held as the 2-of-2 export. Admins sign its **hash** (the numbers are not
     shown before both signatures, as with every Neutral Ground output); on release the control plane reads it with
     `released_output`, validates it again and checks the hash, then shows it.
   A sheet that fails validation is never stored (409, event `score.sheet_rejected`).
5. `/sign` (admin of each side): `neutralground.api.sign_export`. When released (2-of-2), the ground is wiped
   automatically and the sheet becomes visible to the agreed audience (`GET /v1/score/public/{id}` if public).
   `/wipe` at any time; an unreleased sheet is destroyed with the room.
- **Run cap**: at most `AGORA_SCORE_MAX_RUNS_PER_PAIR` (default 3) scored runs per pair of parties, to limit
  repeated probing of the private data through many sheets.

## Routes (`/v1/score`)
`POST|GET /proposals`, `GET /proposals/{id}`, `POST /proposals/{id}/approve|reject|manifest|inputs|run|sign|wipe`,
`GET /public/{id}` (no auth; only released public sheets). Non-members get 404.

## api.py
- `released_sheet(db, proposal_id) -> dict | None`
- `validate_schema(schema) -> dict`, `validate_sheet(schema, sheet) -> dict` (pure)
- `export_user_data(db, user_id)`, `delete_user_data(db, user_id)`

## Events
Publishes `score.proposed`, `score.opened`, `score.sheet_rejected`, `score.released` {proposal_id, sheet_sha256,
visibility}, `score.wiped`. Consumes `user.deleted`.

## Honest limits (what depends on the sealed environment)
Everything that makes "neither side can see the other's model or data" true lives in Neutral Ground's server image
and host, which are not built (fake provider; see `neutralground/README.md`). Without confidential-computing
hardware it is a promise plus an audit log (container provider: the Agora operator can read staged inputs).
Models that live only behind a paid API cannot enter. The `GroundScorer` runs real evaluation code in a container
(verified with real Docker, `tests/score/test_score_ground.py` with `AGORA_LIVE_DOCKER=1`); the scoring entrypoint
is standard-library Python only (python:3.12-alpine, no pip, no GPU), and one admin starts the run. Bounded precision and run caps reduce, but do not eliminate,
leakage of private data through scores. Payment is sandbox only; Agora never holds funds.
