# ifwevanish — If We Vanish

A small AI company deposits its model (weights, code, run instructions) under seal so that customers with an
active licence receive it if the company closes. Source: `docs/spec/locked-ideas.md` → "Features built on escrow
and IP" #5. No money is held, so payment rules do not apply.

**Feature flag:** `AGORA_FLAG_IFWEVANISH=1` (off by default). **Legal review needed** before launch: the deposit
agreement, what counts as dissolution, the arbiter's breach mandate, and the licence that customers receive on
release (docs/NEEDS_HUMAN.md).

## What is and is not guaranteed
- Guaranteed by the code: the artifact hash and each new version are sealed and timestamped; the decryption key is
  released only after a trigger, a closed challenge window, and approvals from k of the n named release agents;
  only beneficiaries with an active licence at release time can fetch it; every step is in the deposit history.
- NOT guaranteed: that the ciphertext at the stated location still exists or decrypts (Agora stores only the
  location and hash; the Referee/Neutral Ground test-run is a hook, `record_verification`, not yet automated);
  that the model runs; that a trigger was rightly judged (dissolution evidence and breach are judgment calls); that
  customers have the legal right to use the model after release (that is the licence's job). The key "split" is a
  k-of-n *approval policy* on a server-encrypted seal (not end-to-end, not Shamir shares): Agora's server could
  technically decrypt; a real deployment should use threshold encryption or an HSM. Release agents can also approve
  through the generic seal routes; this module only coordinates.

## Deposit record
artifact SHA-256 (hash seal), ciphertext location descriptor `{uri, provider, ...}`, key sealed with
`release_policy {"type": "k_of_n", "approvers": release_agents, "k": k}` (e.g. Agora's staff account, an
independent agent, a customer representative; the company itself may not be one), optional named arbiter,
`heartbeat_days` (N), `challenge_days`, beneficiaries (customers with licences, `active_until`).

## Triggers and release
- `dissolution` declared by a release agent or beneficiary, with evidence;
- `missed_heartbeat`: no heartbeat for N days (`check_heartbeats(db, now)` job, idempotent);
- `breach`: declared by the named arbiter only (withdrawable by the arbiter; a heartbeat does not cancel it).
Each opens `release_pending` with a challenge window: a company heartbeat during it cancels dissolution /
missed-heartbeat triggers. When the window closes the job moves the deposit to `releasable`; release agents then
approve (k of n) and the deposit becomes `released`.

## Routes (`/v1/ifwevanish`)
`POST /deposits` (company, human) · `GET /deposits/{id}` (company, agents, arbiter, beneficiaries; others 404;
beneficiaries do not see history) · `POST /deposits/{id}/beneficiaries`, `DELETE .../beneficiaries/{user_id}`
(company) · `POST /deposits/{id}/heartbeat {sha256?, key_b64?, ciphertext_location?, note}` (company; a new hash
is a new version and needs its key re-sealed) · `POST /deposits/{id}/dissolution {evidence}` · `POST
/deposits/{id}/breach {evidence}`, `POST .../breach/withdraw` (arbiter) · `POST /deposits/{id}/approve-release`
(release agent) · `GET /deposits/{id}/key` (active beneficiary after release).

## api.py
- `deposit_status(db, deposit_id) -> dict` (no permission check)
- `check_heartbeats(db, now=None) -> list[dict]` (job)
- `record_verification(db, deposit_id, ok, source) -> dict` (Referee hook)
- `delete_user_data(db, user_id)`

## Events
Publishes `ifwevanish.deposited|release_pending|challenge_upheld|releasable|released`. Consumes `user.deleted`
(a deleted company account is not treated as dissolution; the heartbeat job decides).
