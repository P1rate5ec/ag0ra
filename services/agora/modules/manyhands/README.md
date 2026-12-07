# manyhands: Many Hands (one small experiment, ~20 labs, authorship agreed first)

A proposer writes one exact protocol; matched labs (groups) run it and results pool into one study.
**Not legal advice**: the authorship terms are a shared statement of intent, not a binding contract; ethics approval at each
site is the labs' own responsibility (no human or animal studies are vetted here).

## Flow
1. `POST /studies` draft: protocol, materials, `data_schema` (`{"fields": {name: {type: number|integer|string|boolean|enum, required, min, max, values}}, "max_rows"}`),
   `target_labs`, `deadline`, `authorship_rule` (alphabetical_by_lab | submission_order | proposer_first_then_alphabetical | proposer_first_then_submission_order), extra terms.
   `PATCH` bumps the version while draft.
2. `POST /studies/{id}/freeze`: canonical snapshot (protocol, materials, schema, terms, version) hashed and sealed with
   `seal.api.seal_hash` (kind `manyhands_protocol`; local hash kept if seal fails). After this nothing can change; recruiting opens.
3. `POST /studies/{id}/recruit` {query?, limit}: `matching.api.search_people` (block-filtered), invitations + notifications.
   Studies are also listed at `GET /studies`.
4. `POST /studies/{id}/join` {group_id, terms_hash, signed_name} (`require_human`, caller must be a member of the lab group; the
   `terms_hash` must equal the sealed one, so labs sign before seeing any results). One lab per group, capped at `target_labs`.
5. `POST /studies/{id}/submissions` {data: rows, protocol_version, deviations: [..]} (deviations is mandatory, `[]` = none):
   validated against the schema, sealed (kind `manyhands_submission`), cannot be replaced. After the deadline it is accepted but flagged `late` until release.
   `POST /dropout` marks a lab as dropped.
6. Blinded: `GET /labs` and `/progress` show statuses only. `GET /results` is 403 until all active labs are in or the deadline has passed, then the
   pooled summary is built (lazily, or by `POST /release` / the `api.release_due` job) and shown to the proposer and the labs.
   Release logs `ledger.api.log_contribution` (kind `data` in each lab's group, kind `idea` in the proposer's group if given) and hands
   off to `publishing.api.create_manuscript_shell` (a draft in the proposer's group, stored as `manuscript_id`; no group or a
   failure = no draft, logged, release still succeeds).

Other routes: `GET /terms-template`, `GET /mine`, `GET /studies/{id}`, `POST /studies/{id}/decline`, `GET /submissions/mine`.
Ownership: proposer-only routes 404 for others; drafts are invisible to others; lab routes need a lab membership.

## api.py
`study_summary(db, study_id) -> dict | None`, `release_due(db) -> int` (for a scheduler), `export_user_data(db, user_id) -> dict`, `delete_user_data(db, user_id)`.

## Events
Publishes `manyhands.frozen|lab_joined|submitted|released`. Consumes `user.deleted` (invites deleted, signed names removed, identities
pseudonymised, unreleased proposals cancelled; sealed science is kept).

## Stubbed / not done
No ethics-approval tracking; no ledger agreement document (terms live in the study); no scheduler wired for `release_due`; pilot-results blinding is by design (there are none before signing).
