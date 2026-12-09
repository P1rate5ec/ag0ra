# payments

Group and user wallets, split plans, monthly contributions, sponsors, and hosted checkouts by card (Stripe)
or crypto (BTCPay Server). **No real money moves in this repo**: the default provider is `FakeProvider`;
the Stripe and BTCPay adapters are written but never configured or called in tests.

## Not custody (read this first)
Agora does **not** hold customer funds. A wallet here is a *ledger record* of funds that are held by:
- the licensed payment partner for cards (Stripe: customer balance / Stripe Connect connected account), or
- the group's **own** BTCPay Server store for crypto (non-custodial for Agora).

The ledger mirrors what the custodian reports (webhooks) so the app can show balances, who has paid and
pay bills. Before any real money moves a payments lawyer must confirm this structure (money transmission,
MiCA, KYC/sanctions duties). See `docs/NEEDS_HUMAN.md`. The UI must say: "Funds are held by Stripe / your
group's BTCPay store, not by Agora."

## Money rules
- Integer minor units only (`amount_minor`), never floats; non-positive / non-integer / bool amounts -> HTTP 400.
- Double-entry: every posting (`payments_transactions`) has entries (`payments_ledger_entries`) summing to 0.
  Accounts: `wallet:<id>`, `external:<provider>`, `spend:<what>`. Append-only; balances = sum of entries.
- Every write needs an idempotency key, unique per operation kind and wallet (`scope` = `<kind>:<wallet id>`, the
  paying wallet for a transfer): the same key on two wallets is two independent operations. Kimi audit C1: within
  its scope a key is replayed only for the IDENTICAL request.
  Each transaction stores a sha256 fingerprint of the whole request (kind, currency, amount, memo, every posted
  line: source and destination accounts, optional `operation`). A replay recomputes it from the stored entries
  (proof money moved for that request) and compares; any difference (other wallet, deal memo, amount, currency,
  spend account, direction, operation) -> `IdempotencyConflict` (HTTP 409 `Conflict`, also a `ValueError`),
  never a silent "already done". Concurrent inserts of one key are resolved the same way (replay or 409).
- `operation="<type>:<id>"` (optional on every write) names the owning operation: at most one transaction per
  (kind, operation), whatever key a retry uses. Checkouts use `checkout:<id>`, pool covers `contribution:<id>`.
  Callers should also namespace keys with their own ids (escrow: deal id).
- Concurrency: a write first `UPDATE`s the wallet's `version` (row lock on Postgres, write lock on SQLite),
  so two concurrent charges cannot both pass the balance check.

## `api.py`
```python
get_or_create_wallet(db, owner_kind, owner_id, currency="USD") -> dict  # {"wallet_id","balance_minor","currency"}; owner_kind group|user|pool
wallet_balance(db, wallet_id) -> int
charge_wallet(db, wallet_id, amount_minor, memo, idempotency_key, operation=None) -> bool   # False if insufficient (nothing recorded)
charge_wallet_result(db, wallet_id, amount_minor, memo, idempotency_key, operation=None) -> dict  # {ok, replayed, transaction_id, entry_ids}: the actual (original, on replay) ledger rows
credit_wallet(db, wallet_id, amount_minor, memo, idempotency_key, source="manual", operation=None) -> None
transfer_between_wallets(db, from_wallet_id, to_wallet_id, amount_minor, memo, idempotency_key, operation=None) -> bool
create_checkout(db, wallet_id, payer_user_id, amount_minor, method="card"|"crypto") -> dict  # {"checkout_id","url","status",...}
set_low_balance(db, wallet_id, threshold_minor, grace_days=7) -> None
export_user_data(db, user_id) -> dict
```
`create_checkout` only returns a hosted URL; the wallet is credited when the provider's signed webhook
reports payment (idempotency key `checkout:<id>`). Callers must check membership themselves.
The pay-it-forward pool is `get_or_create_wallet(db, "pool", "pay_it_forward")`.

## Routes (under `/v1/payments`)
| Method | Path | Who |
|---|---|---|
| GET | `/groups/{group_id}/wallet` | group members |
| GET | `/me/wallet` | self |
| GET | `/pool` | any signed-in user (balance only) |
| GET | `/wallets/{wallet_id}/ledger` | owning group's members / owner; pool: admins |
| POST | `/wallets/{wallet_id}/checkout` `{amount_minor, method}` | humans only; group members (group wallet), self, anyone (pool) |
| GET/POST | `/groups/{group_id}/plans` | GET members; POST group admin (or governance proposal) |
| PATCH/DELETE | `/plans/{plan_id}` | group admin (or governance proposal) |
| GET | `/groups/{group_id}/contributions?period=YYYY-MM` | group members |
| POST | `/groups/{group_id}/contributions/open` | group admin; opens this month's requests |
| POST | `/contributions/{id}/checkout` `{method}` | humans; the member or any group member as sponsor |
| POST | `/contributions/{id}/cover-from-pool` | group admin, humans only |
| POST | `/webhooks/{fake|stripe|btcpay}` | provider (signature verified over raw body) |
| GET | `/admin/webhooks?status=dead|held|pending|processed|ignored` | admins: the webhook inbox (dead letters by default) |
| POST | `/admin/webhooks/{id}/retry` | admins: retry a dead-lettered or held webhook after fixing its cause |

### Webhook inbox (Kimi audit C5, `inbox.py`)
A verified webhook is written to `payments_webhook_inbox` (unique per provider + event id) and COMMITTED before it
is processed. Answers: 200 once applied / ignored / held / dead-lettered; **503** while it cannot be applied yet (checkout
not committed yet, refund before payment, processing error), so the provider retries too. Pending rows are
retried by the checkout's own commit (side effect `payments.reconcile_checkout`), by redeliveries and by the
worker job `payments.process_webhook_inbox` (every minute); after 3 days (Stripe's retry window) they become
`dead`, listed for staff. Underpayment/overpayment, wrong currency and refunds larger than the top-up are `held`
at once for staff review (nothing posted, answered 200 `held_for_review`). Duplicate, late and out-of-order
events apply once: a late "paid" after a refund does nothing; "paid" after "expired" still credits.
Refund events carry the CUMULATIVE refunded amount (Stripe `amount_refunded`): `payments_checkouts.refunded_minor`
keeps what was debited so far, each event debits only the increase (key/operation `refund:{checkout}:{cumulative}`),
duplicates and late smaller totals debit nothing, the checkout stays `paid` until fully refunded, and a total above
the top-up is held for staff. Card top-ups (`POST /wallets/{id}/checkout`) go to the caller's own/group wallets or the
pay-it-forward pool only, never into deal escrow wallets or `escrow_fees`.

Checkout/pay routes use `require_human`. Plan changes go to a governance vote when the group's charter
money rule (`governance.api.charter_rules(db, group_id)["money"]`) mentions a vote/agreement/consent: the route
calls `governance.api.propose(db, group_id, user_id, "payments_split_plan", payload, title)` and returns
202 `{"status":"proposed","proposal_id"}`. `handlers.py` registers the `payments_split_plan` action with
`governance.api.register_action`, which applies the change when the vote passes. Without the governance module,
group admins decide directly. Note: governance's default ("standard") rules say spending needs a vote, so by
default plan changes are voted on.

## Events
Published: `payments.wallet_low`, `payments.wallet_grace_expired` (both `{wallet_id, owner_kind, owner_id}`,
each once per low episode), `payments.topup_paid` `{wallet_id, checkout_id, amount_minor, payer_user_id}`,
plus `notify` reminders (`payments.contribution_due`, `payments.wallet_low`, `payments.share_sponsored`).
Consumed: none via events; governance calls our registered `payments_split_plan` action handler.

## Splits
`single` (one payer), `equal` (all human members), `custom` (`shares_bps` summing to 10000). Largest-remainder
rounding: shares always sum to the exact monthly amount; ties go to the lower user id.
`service.run_daily(db)` (call from a worker once a day; no core scheduler yet) checks low balances, opens the
month's contribution requests and sends up to 3 reminders per request.

## Providers (`providers/`)
`PaymentProvider` protocol: `create_checkout`, `parse_webhook` (verify + normalise), `refund`, `payout`.
- `FakeProvider` (default): in-memory, HMAC-signed fake webhooks.
- `StripeProvider`: Checkout Sessions, `Stripe-Signature` verification (tested with a test secret), refunds,
  Connect transfers for payouts. Uses httpx; never called in tests.
- `BTCPayProvider`: Greenfield API invoices, `BTCPay-Sig` HMAC verification (tested), refunds, payouts.
Enabled only by `AGORA_PAYMENTS_CARD_PROVIDER=stripe` / `AGORA_PAYMENTS_CRYPTO_PROVIDER=btcpay` plus keys.
**Run live (phase 1C, `scripts/live_money.sh`, no real money or accounts):**
- `BTCPayProvider` against a real BTCPay Server 2.4.7 + NBXplorer on a regtest Bitcoin Core node with a
  watch-only store: invoice created through `api.create_checkout`, paid on regtest, BTCPay's own
  `InvoiceSettled` webhook received, its `BTCPay-Sig` verified by the adapter, posted to `/webhooks/btcpay`,
  wallet credited once (replay ignored). The refund (`/invoices/{id}/refund`) and store payout (`/payouts`,
  `payoutMethodId=BTC-CHAIN`) calls are accepted by the server; both only create claims (pull payment /
  payout awaiting approval) because the store is watch-only. Event names `InvoiceSettled` confirmed.
- `StripeProvider` request shapes (Checkout Session, Refund, Transfer) accepted by stripe-mock (Stripe's
  OpenAPI-driven mock). Not run against Stripe itself.
Still needed: a real BTCPay server per group (or hosted), Stripe account and approval, lawyer sign-off on group
wallets (COMPLIANCE.md Q5), and a human decision on paying VPS bills (`payout`).
