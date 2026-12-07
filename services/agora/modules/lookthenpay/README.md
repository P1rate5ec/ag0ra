# lookthenpay — Look, Then Pay

A seller places a dataset or model **sealed** on Neutral Ground; a fixed script checks it is what was promised;
on a pass the decryption key and the money change hands **at the same moment**; on a fail the buyer is refunded
and the ground is wiped. Source: `docs/spec/locked-ideas.md` → "Features built on escrow and IP" #1.
Cheap first version: scripts only, card "payment on acceptance" (Agora never holds the money).

**Feature flag:** `AGORA_FLAG_LOOKTHENPAY=1` (off by default; routes 404 `feature not enabled`). Needs the
payments-lawyer and Stripe approvals listed for escrow, plus a review of the rights warranty wording.

**What it is not.** A passed check confirms the listed, machine-checkable properties only. It does not prove the
seller owns the rights (the licence and `ipregistry` records travel on the Deal Card as claims). Not legal advice.

## Flow
1. Seller `POST /listings` — descriptor, promised properties as assertions
   (`row_count_at_least{min}`, `columns_include{columns}`, `sha256_equals{sha256}`, `metric_at_least{metric,min}`,
   `format_is{format}`), artifact SHA-256, price.
2. Buyer `POST /listings/{id}/purchase`.
3. Seller `POST /purchases/{id}/deposit {key_b64, ciphertext_location, arbiter_id?}` — key sealed with
   `seal.api.seal_payload(store_ciphertext=True, release_policy all_of [seller])`, encrypted artifact loaded on the
   ground, escrow deal created via `escrow.api.create_deal` with one `seal_unsealed` milestone on the key seal;
   seller signs.
4. Buyer `POST /purchases/{id}/fund` — signs and starts card checkout; funded on the processor webhook.
4b. With the sealed ground: seller `POST /purchases/{id}/artifact` (raw body; must hash to the listing's sha256).
5. Anyone of the two `POST /purchases/{id}/check` — **pass/fail per assertion only**: `Checker.evaluate` on the fake
   ground, or `SealedGround.check` (the whole check runs sealed; below).
   - all pass → atomic exchange: inside one SAVEPOINT, key seal released first (DB), then
     `escrow.api.release_on_check` pays the seller. Any failure rolls the savepoint back: the key stays sealed,
     state `exchange_failed`. Re-running `/check` retries (processor calls are idempotent per milestone, so a
     retry never pays twice); `/abandon` refunds and wipes.
   - any fail → `escrow.api.refund_milestone` + ground wipe (`wipe pending` noted if the wipe failed).
6. Buyer `GET /purchases/{id}/key` once exchanged.

Routes check ownership (buyer/seller only; outsiders get 404). Money and signing steps need a human.

## api.py
- `create_listing(db, seller_id, title, descriptor, assertions, artifact_sha256, price_minor, currency="USD") -> dict`
- `purchase_status(db, purchase_id) -> dict` (no permission check)
- `run_check(db, purchase_id) -> dict` (system trigger)
- `delete_user_data(db, user_id)`

## Events
Publishes `lookthenpay.listed|requested|deposited|exchanged|exchange_failed|refunded`. Consumes `user.deleted`.

## Sealed check (phase 1C)
`AGORA_LTP_GROUND=sealed` (or auto when `AGORA_NEUTRALGROUND_PROVIDER=container`) selects `sealed.SealedGround`:
the artifact is held outside the DB (`AGORA_LTP_HELD_DIR`) after its hash matched; `check_job.py` (the fixed
script: sha256, format csv/json, rows, columns, metrics) runs as a one-shot sealed job
(`neutralground.api.sealed_job`: artifact read-only at `/in/a`, no network, read-only root, non-root, limits) and
writes only `results.json` ({id: bool}); anything else counts as every assertion failing. A check without a placed
artifact is refused (409, nothing moves). Wipe deletes the held artifact. Tested end to end with the fake Docker
client and with real Docker (`tests/lookthenpay/test_sealed_check.py`); escrow stays on its fakes.

## Stubbed
The default ground/checker are fakes (`checker.py`). The held artifact is plaintext on the Agora host (the operator
can read it; no confidential computing); the seller's encrypted copy and key flow are unchanged. Group-to-group
Neutral Ground sessions are not used (listings are user-to-user). The Referee (`referee.api.run_check`) can replace the fixed script
later. Crypto rails are not offered here yet.
