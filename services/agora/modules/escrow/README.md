# escrow

Milestone escrow for paying collaborators and trading work (analysis, datasets, Missing Piece hires,
replication bounties, workspace costs) by card or crypto.

**What this is not.** Agora never holds or controls deal money and can never move it on its own
(design rule from the Bank of Canada's 19 Dec 2025 marketplace policy; see `COMPLIANCE.md`):

- Cards: **"payment on acceptance"**, not escrow. The processor holds the money in the **seller's own connected
  account**; Agora only controls when it pays out. Stripe says it does not provide escrow (quote from
  locked-ideas.md, not re-verified) and lists "Escrow services" as a restricted business, so **Stripe must approve
  the exact flow in writing** before launch (docs/NEEDS_HUMAN.md). KYC, sanctions screening and tax forms are the
  partner's job.
- Crypto: non-custodial 2-of-3 P2WSH multisig with keys held by **buyer, seller and the named arbiter**. Agora
  holds no key (`key_mode="arbiter"`). The wave-1 mode with an Agora KMS key (`key_mode="legacy_agora"`) is
  **LEGACY and OFF** (`EscrowConfig.legacy_agora_key=False`); only the wave-1 tests turn it on.
- Second crypto option: an existing audited smart contract holding USDC, behind the `StablecoinEscrow` interface
  (`stablecoin.py`, fake only, flag `AGORA_FLAG_ESCROW_STABLECOIN`, not wired into deals). Agora writes and
  deploys no contract. Which contract to use, and the review of its audit, are human/legal decisions.
- Not legal, tax or financial advice. **No real money moves anywhere in this code.**

## Deal Card (`dealcard.py`)

Every deal is one object: parties (with `profile.api.persona_for`), deliverable, the check it must pass, price
and fee, milestones, licence (terms + `ipregistry` record ids, resolved via `ipregistry.api.get_record`), the
**named arbiter**, release rules (review window, delivery deadline, grace), payment rail label.
`GET /v1/escrow/deals/{id}/card` returns it to the buyer, the seller or the named arbiter (everyone else gets 404).
Card terms can be edited only in `draft` (`PATCH .../card`). Both sides then sign exactly what they saw.

## Named arbiter

- Named before funding (`create_deal(arbiter_id=)` or `POST /deals/{id}/arbiter`; naming one resets both
  signatures). Conflict check (`dealcard.conflicts`): is a party; blocked; connected (`requests.api.are_connected`);
  shares a group; shares co-authors (`integrations.api.coauthor_keys` intersection). If the card lists
  `expertise`, `matching.api.fields_of` must overlap it.
- Accepts the role (`POST .../arbiter/respond {accept, pubkey}`) before the deal can be funded. On crypto deals
  the arbiter registers its own public key, which becomes the third multisig key. Ties are re-checked at acceptance.
- Can do **only three things**: `pay_seller`, `refund_buyer`, `split` (buyer_bps)
  (`POST .../arbiter/decide`, `ConfigDict(extra="forbid")`, so no destination field exists). Money can go only to
  the buyer (refund on the original charge / multisig output) or the seller (connected account / output). This is
  enforced in `dealcard.outcome_to_bps` and `settlement.apply_resolution`, and tested in
  `tests/escrow/test_dealcard_arbiter.py`.
- The arbiter's own deal list reads the indexed `escrow_deals.arbiter_id` column (set on nomination; status still
  comes from `meta.arbiter`), not the event log (audit M4).
- With an accepted arbiter, disputes go to the arbiter. With no arbiter, the **governance dispute ladder** is the
  fallback (unchanged). A structured `{buyer_bps, seller_bps}` resolution is accepted either way.
- Draw (`arbiterdraw.py`): `POST /deals/{id}/arbiter/draw` proposes three arm's-length experts
  (`matching.api.search_people` filtered by the conflict check); each side `POST .../arbiter/strike {candidate_id}`
  once; the remaining one is nominated and must still accept.
- Evidence pack for card chargebacks: `GET /deals/{id}/evidence-pack` (card + audit trail + delivery evidence).
- Not built yet: the 72-hour no-show reserve arbiter, the final backstop date, the appeal panel of three.

## Release rules (`rules.py`): nothing gets stuck

- Two signatures: the seller delivers and the buyer approves (unchanged).
- Passed check: automatic conditions `hash_match`, `seal_unsealed`, `referee_check` (a `referee.api.run_check` result fed by
  `record_referee_result`; pass = every answer "yes") and `score_threshold` (score recorded by `record_score` from House
  Exam/Score) release a delivered milestone through `release_on_check`, without waiting for the buyer.
- Time-outs: `tick(db, now)` (idempotent job). A buyer silent through `review_window_hours` after delivery means
  the milestone is released to the seller, unless its automatic check fails. A seller who misses the
  milestone/card deadline plus `grace_hours` means that milestone is refunded to the buyer. Disputed deals are frozen.
- Crypto: a check pass or a time-out prepares a spend that the arbiter co-signs with the favoured side.

## Agents

AI-initiated deals (`create_deal(agent_id=)`, or an agent calling `POST /deals`) must pass
`passport.api.authorize_spend(db, agent_id, amount_minor, purpose, counterparty_id)`. If that module is missing, a human
must create the deal.

## State machine

```
draft -> proposed -> accepted (buyer+seller sign, require_human) -> funded -> in_progress
in_progress: each milestone pending -> delivered (seller) -> releasing -> released
  (card: releasing while the partner payout runs after commit; crypto: releasing until two keys sign)
all milestones released -> released -> closed   (a milestone waits in releasing until the partner confirms;
  failed -> payout_failed -> retry -> releasing; a returned payout reopens a closed deal as settling)
accepted -> funding_held (partner amount/currency/account/deal mismatch) -> funded | accepted (staff review)
funded|in_progress -> disputed (either party) -> resolution split per milestone (refunded | split) -> closed
draft|proposed|accepted -> cancelled (either party; never after funding)
```

Every transition checks the actor (only the buyer funds/approves, only the seller delivers/starts, outsiders get
404) and is idempotent (repeat calls are no-ops; `Idempotency-Key` header on fund/approve). Every transition writes
an `escrow_events` audit row and publishes `escrow.<action>`.

Card payouts (`payout.py`, audit C2): approve, release-on-check, time-outs, refunds and dispute splits lock the deal
row and claim the milestone with a conditional UPDATE (`-> releasing`), storing the planned partner calls with
server-only keys (`release:{mid}`, `check_release:{mid}`, `timeout_release:{mid}`, `timeout_refund:{mid}`,
`resolve:{dispute}:{mid}:r|t`). The side-effect outbox (`escrow.card_payout`) calls the partner after commit and
records the result (`milestone_released|milestone_refunded|milestone_settled`, then `released`/`closed`). Failures
retry with the same keys; `tick` re-drives payouts stuck in `releasing` for 10 minutes. The client `Idempotency-Key`
only dedupes the approval (`release_approved` event); it never reaches the partner. The money routes commit before
answering, so the reply shows `released` when the partner answered at once. Service callers that never commit see
`releasing` (tests call `sideeffects.drain(db)`). A resolution applies once per dispute (`resolution:{id}` event);
a local dispute resolves only while `open` and its deal is `disputed`.

Payout confirmation and rails (Kimi audit C3/C4): each money movement of a claimed milestone is an
`escrow_payouts` row (`requested -> pending -> paid | failed`, `paid -> reversed`), with the server key, amount,
currency, destination, partner ref, last partner event id and last check. The outbox executes each row on the deal's
own rail: **card** = partner payout/refund, which stays `pending` until the partner confirms it (`payout.paid`/
`payout.failed`/`payout.canceled`/`payout.updated`/`refund.updated` webhooks, matched by the partner ref and checked
against the planned amount/currency; or a status poll that `tick` enqueues for rows pending over an hour);
**group_wallet** = balanced internal-ledger transfers out of the deal's own escrow wallet (`walletrail.py`), never
the card partner. A milestone becomes `released/refunded/split` only when all its rows are `paid`; any failure
moves it to `payout_failed` (deal stays open, never closes, cannot be refunded or re-split meanwhile). A paid payout
the bank later returns is `reversed`: the milestone goes back to `payout_failed` and a closed deal to `settling`.
`POST /deals/{id}/milestones/{mid}/retry-payout` (either party or a moderator) re-sends the failed movements with
new keys (`...:retry{n}`) to the same destinations; the deal closes once everything is paid. Duplicate and stale
partner events change nothing (failed is terminal for a row).

Crash safety (independent review, money #3; `payoutsend.py`): `escrow.card_payout` and `escrow.funding_refund` are
**isolated** side effects (each row in its own session; progress committed with `sideeffects.checkpoint`). A card row
goes `requested -> sending` (with `sent_at`) and that is COMMITTED before the partner call; no deal lock is held
across HTTP. A row found `sending` after its 5-minute lease (crash, lease loss, rolled-back batch) is first looked up
at the partner by its server key (`find_by_key`: Stripe list API filtered by `metadata[agora_key]`, set on every
payout/refund) and only re-posted if the partner has none; a partner without lookup leaves it `sending` for staff.
Re-drives (`reconcile`, after the outbox dead-letters) are counted: after `MAX_REDRIVES` (3) the milestone is
`escalated` (event `payout_escalated`, parties notified, listed by `agora.ops.money_inventory`) instead of looping;
a moderator's `retry-payout` on an escalated `releasing` milestone resumes it (event `payout_resumed`).
Observability: log lines `escrow payout escalated to staff`, side-effect `last_error`, `escrow_payouts.last_error`.

Legacy group-wallet deals (review money #1; `legacyfund.py`, migration `d9e0f1a2b3c4`, review script
`python -m agora.ops.escrow_legacy_backfill [--apply]`): deals funded before the deal escrow wallet existed get
their unsettled milestone total credited into `escrow_deal:<id>` offset against `spend:general` (operation
`escrow_backfill:<id>`); ambiguous deals are quarantined for staff (`meta.legacy_funding`, event
`legacy_funding_quarantined`, releasing milestones escalated), never guessed.

Funding checks (Kimi H11): a card `funded` event funds the deal only when the partner object's amount received
equals the deal total, the currency matches, the payment carries this deal's metadata and landed on the seller's
connected account. Otherwise (including a missing amount) the deal goes to `funding_held` (not funded) and a
moderator decides with `POST /deals/{id}/funding-review {accept, note}`: accept -> funded; reject -> the received
amount is refunded after commit, on the connected account the money actually landed on (recorded in the
`funding_held` event), and the buyer can fund again (new server key `fund:{id}:a{n}`). Provider keys are
always server-derived per deal (`fund:{deal}`), so a client `Idempotency-Key` reused across deals cannot cross them.

Group funding (Kimi C2): only a passed **`escrow_fund`** vote of the buyer group whose payload equals
`fundingvote.funding_terms(deal)` (deal id, group, seller, amount, currency, fee, milestone amounts and a digest of
every agreed term) funds the deal, once (`escrow_deals.group_vote_id` is unique). Charter, admission and `custom`
votes never move money. `POST /deals/{id}/funding-vote` (buyer-group admin) opens that vote; fund with its id.
Funding moves the total from the group wallet to the deal's own `pool` wallet `escrow_deal:<id>`; releases pay the
seller's user wallet (net) and the `escrow_fees` pool; refunds go back to the group wallet.

Milestone acceptance conditions: `hash_match` (params.sha256 must be among the delivered SHA-256 hashes),
`seal_unsealed` (params.seal_id; checked lazily with `seal.api.get_seal` / `is_released`; buyer can
`verify_payload`), `both_sign_off` (seller delivers + buyer approves), `deadline` (delivery must happen before it).

Money: integer minor units (cents / satoshis). Fee in basis points (default 300, configurable in
`compliance.EscrowConfig`; only moderators may override per deal). `money.py`: fee rounds half up; seller net +
fee always equals the gross; dispute splits floor the buyer's share, fee only on the seller's share, parts always
sum exactly.

## Routes (`/v1/escrow`)

| Method | Path | Who |
|---|---|---|
| POST | `/deals` | human; buyer or seller (group admin for `buyer_group_id`) |
| GET | `/deals`, `/deals/{id}`, `/deals/{id}/audit` | parties |
| POST | `/deals/{id}/propose` | creator |
| POST | `/deals/{id}/sign` | buyer, seller (human) |
| POST | `/deals/{id}/pubkey` `{pubkey, payout_address?}` | buyer, seller (crypto, before funding; the address their share/refund is paid to, checked against the deal's network) |
| POST | `/deals/{id}/seller-account` `{country, return_url, refresh_url}` | seller (card, before funding): connected account with manual payouts + hosted onboarding link |
| POST | `/deals/{id}/cancel` | parties, before funding |
| POST | `/deals/{id}/fund` `{vote_id?, client?}` | buyer (human). Web-only: refused for `X-Agora-Client: ios/android` |
| POST | `/deals/{id}/check-funding` | parties (crypto: asks the `ChainWatcher`) |
| POST | `/deals/{id}/start` | seller |
| POST | `/deals/{id}/milestones/{mid}/deliver` `{file_hashes, seal_id, note}` | seller |
| POST | `/deals/{id}/milestones/{mid}/approve` | buyer |
| GET | `/deals/{id}/milestones/{mid}/psbt` | parties, arbiter: the pending spend as a base64 PSBT, who must sign, outputs and miner fee |
| POST | `/deals/{id}/milestones/{mid}/cosign` `{psbt?}` | party whose signature the pending crypto spend needs; with the real coordinator `psbt` (signed in the caller's own wallet) is required and verified |
| POST | `/deals/{id}/dispute` `{statement}` | parties, funded deals |
| POST | `/disputes/{id}/mediator` `{mediator_id}` | moderator (local fallback disputes) |
| POST | `/disputes/{id}/resolve` `{buyer_bps, seller_bps}` | assigned mediator or moderator (local disputes) |
| POST | `/disputes/{id}/apply-split` `{buyer_bps, seller_bps}` | moderator: applies the split decided via governance |
| POST | `/webhooks/card` | partner webhook (signature checked: `X-Signature` fake / `Stripe-Signature`) |
| POST | `/deals/{id}/funding-vote` | buyer-group admin (adult human): opens the `escrow_fund` vote on the exact terms |
| POST | `/deals/{id}/milestones/{mid}/retry-payout` | parties or moderator: re-send a failed/returned payout |
| POST | `/deals/{id}/funding-review` `{accept, note}` | moderator: decide a `funding_held` deal |

## `api.py`

- `create_deal(db, created_by, seller_id, title, milestones, buyer_id=None, buyer_group_id=None, description="", purpose="other", currency="USD", rail="card", fee_bps=None, network=None) -> dict`
  (milestones: `[{amount_minor, description, condition, params, deadline}]`)
- `deal_status(db, deal_id) -> dict` (no permission check: callers must check membership)
- `export_user_data(db, user_id) -> dict` (`{"escrow_deals": [... with audit]}`)

## Events

Publishes `escrow.created|proposed|signed|accepted|pubkey_set|funding_started|funded|started|delivered|
release_approved|milestone_released|milestone_refunded|release_signed|milestone_settled|disputed|mediator_assigned|resolution_applied|
resolution_needs_split|released|closed|cancelled` with `{deal_id, state, actor_id, buyer_id, seller_id}`; plus
`notify` to the counterparty on proposed/funded/delivered/disputed.

Consumes `governance.dispute_resolved` (subject_kind `escrow_deal`). If the payload's `resolution` is
`{"buyer_bps", "seller_bps"}` (dict or JSON string) the split is applied; otherwise (governance resolutions are
free text today, or `resolved: false`) an `escrow.resolution_needs_split` event is recorded and a moderator applies
the split with `/disputes/{id}/apply-split`.

## Integrations (lazy, degrade gracefully)

- `governance.api.open_dispute(..., money=True)` (fallback: local `escrow_disputes` row + moderator-assigned mediator);
  `governance.api.vote_result(db, vote_id)` must be a passed `escrow_fund` vote of the buyer group whose `payload`
  equals the deal's funding terms (fails closed if governance is missing). Escrow registers the `escrow_fund` action
  with `governance.api.register_action` at startup.
- `payments.api.get_or_create_wallet` + `transfer_between_wallets` + `wallet_balance` for group buyers (`walletrail.py`).
- `seal.api.get_seal / is_released / verify_payload` for sealed-result milestones.
- `moderation.api.is_blocked` refuses deals between blocked users. Fails closed: without the moderation module,
  creating a deal answers 503 (audit M13).

## Crypto (`bitcoin.py`, `chain.py`, `psbt.py`)

- `bitcoin.py` (pure Python, public data only): compressed secp256k1 key validation, BIP-67 sorted
  `OP_2 <k1> <k2> <k3> OP_3 OP_CHECKMULTISIG` witness script, P2WSH bech32 address (`bc`/`tb`/`bcrt`),
  `wsh(sortedmulti(2,...))#checksum` descriptor (BIP-380). Tested against BIP-173/BIP-380 vectors; Bitcoin Core
  parses the descriptor and derives the same address (live test).
- `chain.py` **real** `CoreChainWatcher`: Bitcoin Core JSON-RPC; escrow addresses are imported into a
  **watch-only** wallet (`disable_private_keys`, refuses to run on a wallet that can hold keys). Funding with N
  confirmations (`funded_amount(address, min_conf)`, 0 = mempool), transaction confirmations, spend detection,
  broadcast after `testmempoolaccept`. BTC amounts parsed as `Decimal` and converted to integer satoshis exactly.
- `psbt.py` **real** `MultisigPsbtCoordinator` (library: `embit`, pip extra `bitcoin`, bundles libsecp256k1):
  builds a BIP-174 PSBT spending the escrow UTXOs (confirmed, not reserved by another pending spend) to the
  deal's payout addresses; change goes back to the escrow address. **Agora never signs**: each signer downloads
  the PSBT (`GET .../psbt`), signs in their own wallet and posts it back (`POST .../cosign {psbt}`). Accepted
  only if it is the same transaction and every input carries a valid SIGHASH_ALL ECDSA signature by that role's
  registered key. With two required roles it assembles the witness, Core re-validates, it broadcasts.
  Miner fee from the largest party output; party outputs under 546 sat go to the miner fee (reported).
- Wiring: chosen by settings on first use. `AGORA_ESCROW_CHAIN_PROVIDER=bitcoin_core` with `AGORA_ESCROW_BTC_RPC_URL`,
  `_RPC_USER`, `_RPC_PASSWORD` (optional `_NETWORK`, `_WALLET`, `_FEE_RATE_SAT_VB`, `_MIN_CONF`, `_FEE_ADDRESS`) builds
  `bitcoin_core_providers(...)`; `AGORA_ESCROW_CARD_PROVIDER=stripe` with `AGORA_ESCROW_STRIPE_SECRET_KEY`
  (`_WEBHOOK_SECRET`, `_API_BASE`) builds `StripeConnectEscrow`. Defaults stay the fakes (no node, no network);
  production refuses to start on them unless listed in `AGORA_ALLOW_FAKE_PROVIDERS`. Tests use `set_providers(...)` /
  `reset_providers()`. Platform fee output needs `EscrowConfig.btc_fee_address` (set from `AGORA_ESCROW_BTC_FEE_ADDRESS`).
- **Proven live** (`scripts/live_money.sh`, Bitcoin Core 27 regtest, worthless coins): deposit detected in the
  mempool and at 1 and 3 confirmations; release PSBT signed by the buyer in a Bitcoin Core wallet and the seller
  with embit, broadcast, spend detected and confirmed; wrong-key, unsigned and tampered PSBTs refused; full
  deal flow through the escrow service and HTTP routes (two milestones: release with change back to escrow,
  then dispute -> named arbiter refunds buyer, arbiter + buyer sign).
- Release = buyer + seller sign; dispute = the arbiter co-signs with the side the resolution favours.
- **Still needed before mainnet**: external review of `psbt.py`/`chain.py` by a Bitcoin security reviewer;
  the payments lawyer's answer on non-custodial multisig coordination (COMPLIANCE.md Q2); persisting pending
  PSBTs (in memory today: after a restart the spend is rebuilt and re-signed, no funds are at risk); fee-rate
  estimation (`estimatesmartfee`) instead of a fixed sat/vB; RBF/CPFP for stuck spends; wallet-address
  sanctions screening; a hosted node (and its credentials, in a KMS). LEGACY Agora-key mode cannot use the real
  coordinator (no KMS signer exists, by design).

## Card rail (`stripe_connect.py`): payment on acceptance

`StripeConnectEscrow` now uses **direct charges on the seller's connected account with manual payouts**
(COMPLIANCE.md design rule): onboarding creates the connected account (`settings[payouts][schedule][interval]=
manual`) and a hosted onboarding link; funding is a PaymentIntent created with `Stripe-Account: acct_...`, so the
money lands in the seller's own Stripe balance; release is a Payout on that account; refund is a Refund on that
account. No transfers, no `application_fee_amount`, nothing in Agora's balance; Agora's fee is returned as
`fee_to_invoice` and invoiced separately. Webhooks: `Stripe-Signature` with 5-minute replay tolerance;
`account.updated` with charges and payouts enabled marks the seller's deals `kyc_cleared`.
**Proven** against stripe-mock (Stripe's OpenAPI-driven mock; validates parameter names/types, not business
rules) and with a test webhook secret. **Not** run against Stripe: needs Stripe's written approval of this exact
flow, a decision on the controller settings (who pays Stripe fees / carries negative balances; the adapter asks
for an Express dashboard with the platform liable, which Stripe requires for platform-controlled payouts), and a
real account and keys in a KMS. Payouts can only be made once Stripe makes the funds available.

## Compliance hooks (`compliance.py`)

Per-deal cap, per-user open-escrow cap, `kyc_required(deal)` (threshold; KYC done by the partner; card releases
wait for the partner's `kyc_cleared` webhook, crypto deals above the threshold cannot be funded yet),
`sanctions_clear(user_id)` placeholder, `web_only_checkout` flag. All values are placeholders pending legal review.

## New `api.py` functions (wave 2)

`deal_card`, `nominate_arbiter`, `arbiter_respond`, `arbiter_conflicts`, `arbiter_decide`, `propose`, `sign`, `fund`,
`mark_funded`, `deliver`, `approve_release`, `release_on_check`, `refund_milestone`, `record_score`, `tick`,
`delete_user_data`. `create_deal` gained optional `card`, `arbiter_id`, `agent_id`. Consumes `user.deleted`
(deal records are kept as financial records; the user's free text is scrubbed). New events:
`escrow.card_updated|arbiter_nominated|arbiter_accepted|arbiter_declined|score_recorded|spend_prepared|
milestone_refunded|refund_reason|settled`.

## Stubbed / not done

Real Stripe account and approval (adapter proven on stripe-mock only); the crypto items listed under Crypto; arbitration; refunds of a crypto deal by mutual agreement before delivery (use a
dispute); a governance `register_action("escrow_fund")` hook so a passed vote funds automatically.
