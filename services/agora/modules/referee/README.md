# referee: the Forgetful Referee (control plane)

Spec: "Trust between groups" / Forgetful Referee; locked-ideas round 1 #5. A neutral AI reads both sides'
secrets in a sealed environment, answers a few agreed yes/no questions, then is erased. Ends the "you show me
yours first" standoff. **A verdict is a strong hint, not proof**: a side can plant hidden instructions in its
material to steer the referee (it is told to answer `cannot_say` when it notices, which is not a guarantee).

## Flow
1. Party A proposes to party B (`{"kind": "user"|"group", "id"}`) with 1 to 5 questions. For a group party the
   group's human admins act; other members can view. Blocked pairs cannot propose (404).
2. Questions are screened (`screening.py`): single question ending in `?`, starts like a yes/no question
   (Do/Does/Is/Are/Can/Has/...), at most 200 characters, `moderation.api.check_text`, and a heuristic
   extraction-risk screen (no open question words, no "list/quote/repeat/spell/reveal/tell", no
   character/prefix probing, no numeric bisection like "greater than 50", no credential or exact-string probing,
   no either/or, no instruction tampering, no markup or links). `POST /referee/screen` dry-runs it.
3. Both sides approve the exact list (`version`); **any edit bumps the version and resets approvals** (the editor's
   approval is kept for the new version). Approving a stale version is refused (409). Edits stop once a secret is in.
4. Each side submits its secret once (human only). It is stored only as AES-256-GCM ciphertext under its own random
   data key (AAD `agora-referee/v1|<session>|<side>`); that data key is stored only **wrapped** by a per-session key
   that lives in the KeyService (`agora.core.crypto`: Vault/OpenBao transit or a key directory outside the DB),
   never in the app database (`keys.py`). Its SHA-256 is sealed with `seal.api.seal_hash`.
5. When both secrets are in, the session runs **once** through the `SealedRunner`. The output must be exactly one
   JSON object `{question_id: "yes"|"no"|"cannot_say"}` with exactly the approved ids (`runner.validate_output`);
   anything else, or a runner failure, records `cannot_say` for every question and `output_valid: false`.
6. Answers are delivered to both sides in the same transaction (notifications + `referee.answered`), then the
   per-session key is **destroyed in the KeyService** (cryptographic erasure: backed-up copies of the ciphertext
   rows become unreadable), the ciphertexts and wrapped keys are deleted, and a **sealed erasure record** is written
   (`seal_payload`, kind `referee.erasure`, `type: referee.erasure/v2`: session id, reason, time, runner, attested
   flag, question version, the two secret hashes, key service name, `key_destroyed`, `transcript_kept: false`).
   If the key service is unreachable the columns are still cleared and `api.destroy_pending_keys` (periodic job,
   15 min) retries. No transcript is ever stored by this module. Exact guarantees and limits:
   `docs/security/KEYS_AND_ERASURE.md`. The tripwire "execution" switch refuses runs (503) before anything is erased.
7. Cool-down: after a direct run, the same pair (either direction) cannot propose again for
   `AGORA_REFEREE_COOLDOWN_DAYS` days (default 14; HTTP 429). Limits re-probing for a few bits at a time.

## What the control plane guarantees (built and tested)
Membership/role checks on every route (outsiders 404); only humans approve, submit and propose; neither side ever
sees the other's secret or its hash through this API; exact-list consent with reset on edit; one run per session;
strict output validation; erasure of stored ciphertext and key plus a sealed erasure record; cool-down; audit log.

## Runners: where the secrets are read (phase 1C)
Chosen by `AGORA_REFEREE_RUNNER` = `ground` | `local` | `hosted` | `auto` (default; `runner.select_runner_name`):
- **`ground`** (`sealed.GroundRefereeRunner`; auto when `AGORA_NEUTRALGROUND_PROVIDER=container`): the local
  deterministic matcher (`matcher_job.py`, standard library only) runs as a **one-shot sealed job on Neutral Ground**
  (`neutralground.api.sealed_job`): party A's secret at `/in/a/secret.txt`, B's at `/in/b/secret.txt` (read-only),
  the approved questions as arguments, `--network none`, read-only root, non-root, CPU/memory/pids/time limits. It
  writes only `/out/answer.json`; any other output file, a failed run or invalid JSON gives `cannot_say` for every
  question and `output_valid: false`. The ground (staged secrets included) is destroyed right after the run.
  Verified with real Docker (`AGORA_LIVE_DOCKER=1`, `tests/referee/test_referee_sealed.py`).
- **`local`** (`sealed.LocalMatcherRunner`; auto when an Anthropic key is set **without** zero-retention
  confirmation): the same matcher in the API process, vectors from `agora.core.embeddings` (self-hosted model if
  configured). No network.
- **`hosted`** (`InProcessLLMRunner`): sends both secrets to the configured LLM in the API process. Auto only when
  `AGORA_ANTHROPIC_API_KEY` is set **and** `AGORA_REFEREE_ZERO_RETENTION=1` (a human confirmed zero-data-retention
  terms); with no key it is the in-memory FakeLLM (dev/tests; nothing leaves). It cannot run in the sealed container
  (no network there). Secrets go in the user message between markers, never in the system prompt.

**The matcher** answers only overlap/similarity questions ("Do the two projects overlap?", "Are the datasets
identical?"): cosine of feature-hashing vectors (same algorithm as `HashingEmbedder`, tested for equality),
`>= 0.30` yes / `< 0.10` no (strict words identical/same/duplicate: `>= 0.95` / `< 0.70`), in between or fewer
than 5 content words on either side -> `cannot_say`; every other question -> `cannot_say`. Thresholds:
`AGORA_REFEREE_MATCH_YES|NO|STRICT_YES|STRICT_NO|MIN_TOKENS`. Planted instructions cannot steer it, but a side can
pad its material with the other's likely vocabulary: still a strong hint, not proof.

## What is still not sealed/attested (needs a human or hardware)
- No runner is confidential computing (`attested` is always `false`). With the container ground the Agora host
  operator can read the staged secrets and container memory; the staged files sit briefly under
  `AGORA_NEUTRALGROUND_WORK_DIR` (put it on tmpfs) and are unlinked, not securely overwritten.
- Secrets are still decrypted by the API process before staging, and the session key is still held in the same
  database as the ciphertext until erasure (SEC-036 key wrapping: phase 2; not changed here).
- "Erased" means Agora deleted its copies; it cannot prove what a hosted LLM provider kept. The hosted path needs
  an Anthropic key and signed zero-retention terms (human; `docs/NEEDS_HUMAN.md`).
- The real thing: a confidential VM/enclave (AMD SEV-SNP / Intel TDX) with remote attestation, secrets encrypted by
  each party to the attested key, a local open-weight model inside, no disk and no other network.

## Routes (under /v1)
- `POST /referee/screen` {questions}
- `POST /referee/sessions` {party_a, party_b, questions, purpose} (human)
- `GET /referee/sessions`, `GET /referee/sessions/{id}` (members of either party)
- `PUT /referee/sessions/{id}/questions` {questions} (actor of either side, human)
- `POST /referee/sessions/{id}/approve` {version} (human)
- `POST /referee/sessions/{id}/secret` {content} (human; runs automatically when both are in)
- `POST /referee/sessions/{id}/cancel` (erases any submitted secret)
- `GET /referee/sessions/{id}/audit`

## api.py
- `run_check(db, party_a: dict, party_b: dict, questions: list[str], secret_a: str, secret_b: str, requested_by: str,
  origin: str, origin_ref: str | None = None) -> dict` for modules that already hold both parties' agreement to the
  exact questions (escrow Deal Card, Look Then Pay). Screens, encrypts, seals hashes, runs once, erases. One check per
  `(origin, origin_ref)` (409 on repeat). Returns `{session_id, answers, questions, output_valid, attested,
  erasure_seal_id, secret_seals: {a, b}}`. Not subject to the pair cool-down (the origin ref is the limit).
- `propose_session(db, proposer_id, party_a, party_b, questions, purpose="") -> dict`
- `get_result(db, session_id) -> dict` (answers only when `status == "done"`)
- `screen(questions) -> {"ok", "questions", "problems"}`
- `destroy_pending_keys(db) -> int` (periodic job `referee.destroy_pending_keys`)

## Events
Published: `referee.proposed` {session_id}, `referee.answered` {session_id, origin, origin_ref}. Consumed: none.

## Stubbed
Attestation, per-party encryption to an enclave key, an open-weight LLM inside the sealed ground. No feature flag.
