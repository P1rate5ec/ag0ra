# houseexam: House Exam

A group's AI turns the group's own past work into a private test. When a new model comes out it sits the
test (ideally on the group's own server) and the group learns whether to switch. Works for a single team.

## Flow
1. `POST /v1/houseexam/exams` (human, group member): exam with a per-exam **canary string**, a per-group key
   reference (`key_ref`) and the list of providers the group approves to see items (contamination guard).
2. Items: manual (`/items`), the **"Keep as test" button** (`/keep`: a human marks a message or agent output right
   or wrong; approved at once), or **AI drafts** (`/draft`: material the group selected -> LLM via `agents.api.ask_llm`,
   material passed as untrusted messages). Kinds: `exact`, `numeric` (tolerance, optional relative), `rubric`.
   Every AI-drafted or agent-added item stays `draft` until a human member approves it (`/review`, `require_human`).
   Edits on review create a new item version (`supersedes`); retiring bumps the exam version.
3. Runs (`/runs`, human): provider must be in `approved_providers` AND in this run's `consent_providers`.
   The question is sent with the canary appended; any output containing it flags `canary_leak`.
   Grading: exact/numeric are deterministic; rubric items go to a separate judge call (fast tier) that sees
   question, reference, rubric and answer as untrusted data and must answer `SCORE: x` (fails closed to 0).
   Results per run: per-item scores (no content), mean with bootstrap 95% CI.
4. `/compare?current=&candidate=`: paired bootstrap on per-item differences -> `switch` / `do_not_switch` /
   `inconclusive` (fewer than 5 shared items is always inconclusive) plus the items whose pass/fail changed.

## Storage (items never leave the group)
`store.py`: `ExamStore` interface. `LocalEncryptedStore` (default): AES-256-GCM, key derived by HKDF from
`AGORA_HOUSEEXAM_MASTER_KEY` and the group's `key_ref` (dev falls back to a derived key; production must set it,
see NEEDS_HUMAN). This is server-side encryption, not end-to-end. `GroupServerStore` (exam created with
`"store": "group_server"`; 400 unless the group has a live workspace): items live in the group's workspace bucket
through `workspaces.api.storage_put/get/delete`, Agora keeps only `ws:<workspace_id>:houseexam/<random>.bin`. Each item
is encrypted with the same per-group key BEFORE upload (`AGX1 || nonce || AES-256-GCM`, AAD = group id + object key, so
blobs cannot be swapped between items or groups); the storage server sees ciphertext only. Storage down -> 503,
storage full -> 400. Verified live against MinIO (`tests/workspaces/test_live_storage.py`). Honest limit: Agora still
holds the key, so this moves where ciphertext lives, it does not make the items unreadable to Agora.

## Runners (`runners.py`)
`ModelRunner` protocol (`provider`, `label`, `answer(question) -> str`): `FakeRunner`; `BuiltinTierRunner`
(`builtin:fast|standard|deep` via `agents.api.ask_llm`); `EndpointRunner` (`endpoint:<id>`: OpenAI-compatible
`/v1/chat/completions` or Anthropic `/v1/messages` on the group's own server; key read from an env var on the
runner host named by `secret_env`, never stored). Register endpoints with `POST /exams/{id}/endpoints` (group admin).
For running on the group's own server with egress locked to the model endpoint see `infra/exam-runner/`.

## Routes (prefix `/v1/houseexam`)
`POST /exams` (`{group_id, title, approved_providers, store: "local"|"group_server"}`), `GET /exams/{id}`, `PUT /exams/{id}/providers` (admin), `POST|GET /exams/{id}/items`,
`POST /exams/{id}/keep`, `POST /exams/{id}/draft`, `POST /exams/{id}/items/{item}/review`,
`POST /exams/{id}/items/{item}/retire`, `POST /exams/{id}/endpoints`, `POST|GET /exams/{id}/runs`,
`GET /exams/{id}/compare`, `GET /exams/{id}/runner-bundle` and `POST /exams/{id}/runner-results` (for
`infra/exam-runner`; results stored with provider `group_server`). All check group membership.

## api.py
- `get_run(db, run_id) -> dict | None` (score, ci, per-item scores, group_id; no content)
- `run_passes(db, run_id, threshold: float) -> bool` (used by ftlabs acceptance)
- `runs_for_group(db, group_id) -> list[dict]`
- `bootstrap_ci(scores, n=1000, alpha=0.05, seed=7) -> (mean, lo, hi)`
- re-exports `ModelRunner`, `FakeRunner`, `BuiltinTierRunner`, `EndpointRunner`
- `export_user_data(db, user_id)`, `delete_user_data(db, user_id)`

## Events
Publishes `houseexam.exam_created` {exam_id, group_id}, `houseexam.run_finished` {exam_id, run_id, group_id,
model_label, score}. Consumes `user.deleted` (authorship fields anonymised; exams belong to the group).
Calls `passport.api.record_test(db, model_label=, test_kind="house_exam", test_id=, run_id=, score=, ci=, group_id=)`
if a passport module exists (silently skipped otherwise).

## Stubbed / limits
real endpoint runs only tested with a mock transport; rubric grading of open-ended science
answers is unreliable (the judge is a hint, humans own the items).
