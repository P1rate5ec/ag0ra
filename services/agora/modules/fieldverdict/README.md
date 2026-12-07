# fieldverdict: Field Verdict

A standing ranking of AI models **per field**, from blind side-by-side votes by verified practitioners on private
questions from their own work. Questions never get published and are rotated out on a schedule, so they cannot
leak into training data. Cheap first version: one field, monthly, at least 30 verified voters.

## How it works
- **Verified practitioners**: `service.verified_fields(db, user_id)` = topic fields of the user's papers
  (`integrations.api.works_for`) plus profile badges of the form `field:<name>` (`profile.api.persona_for`).
  Only they contribute questions and vote in that field.
- **Questions**: encrypted at rest (AES-GCM, `AGORA_FIELDVERDICT_MASTER_KEY`), visible only to their owner,
  auto-retired after `AGORA_FIELDVERDICT_RETIRE_DAYS` (90) via `api.retire_due` (needs a cron) or by the owner.
  **Gold questions** carry a clearly wrong decoy answer: voters who pick decoys fail gold checks.
- **Answers**: `POST /admin/fields/{field}/collect` runs each active model through the House Exam `ModelRunner`
  (`houseexam.api`). Questions go **only** to models flagged `zero_retention` (provider terms: no training, no
  retention); others are skipped. Provider `fake[:x]` = canned "(no answer)" (dev/tests; refused in production),
  `builtin:<tier>` = House Exam built-in tier, anything else (`llm`, `llm:<tier>`, a vendor name) = the configured
  LLM via `get_llm()` (`runners.py`; fixed system prompt, question wrapped as untrusted in the user message).
- **Blind votes**: `GET /fields/{field}/matchup` gives a question and two anonymised answers (A/B, random order,
  never the voter's own question unless `include_own=true`); `POST /matchups/{id}/vote` {A|B|tie} (human only).
- **Conflicts**: self-declared vendors (`POST /conflicts`) and email domain matching a model's `vendor_domains`;
  conflicted voters never see, and cannot vote on, that vendor's models.
- **Ratings** (`rating.py`, pure): Bradley-Terry (MM, ties = half, weak prior), Elo-like scale, bootstrap 95% CI.
  Voters with >= `MIN_GOLD` (3) gold votes and < `MIN_GOLD_PASS_PCT` (70%) pass rate are excluded.
  Nothing is published until the field has `AGORA_FIELDVERDICT_MIN_VOTERS` (30) distinct voters; a model is
  ranked only with >= `AGORA_FIELDVERDICT_MIN_VOTES` (30) votes from >= 5 voters.
- **Public leaderboard** `GET /leaderboard/{field}` (no auth): aggregates only.

## Routes (`/v1/fieldverdict`)
`GET /me`, `POST /conflicts`, `POST /questions`, `GET /questions/mine`, `POST /questions/{id}/retire`,
`GET /fields/{field}/matchup`, `POST /matchups/{id}/vote`, `GET /leaderboard/{field}`,
admin: `POST /admin/models`, `POST /admin/fields/{field}/collect`, `POST /admin/rotate`.

## api.py
`leaderboard(db, field) -> dict`, `retire_due(db) -> int`, `fit_bradley_terry(votes) -> dict`,
`export_user_data(db, user_id)`, `delete_user_data(db, user_id)` (questions erased; votes kept under a hashed
pseudonym so aggregates stay valid).

## Events
Publishes `fieldverdict.voted` {field}. Consumes `user.deleted`.

## Not done
Released House Exam scores are not yet blended in; inter-voter agreement metric beyond gold checks; monthly
feed post; vendor sponsorship rules; arm's-length checks beyond email domain.
