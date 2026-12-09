# Release channels and feature waves

Source: Kimi "Agora Code Audit and V1 Implementation Plan" (Phase 0 items 1, 2, 5, 6 and exit gate; "Rolling-release
operating model"; Phase 2 items 7 and 10) and the third-pass audit finding N3. the founder's decision (2026-12-07): launch
is the core loop only; every other feature stays in the code, switched off on the server and hidden, and is turned
on in waves.

## The model

Every package in `services/agora/modules/` has one entry in `services/agora/release_manifest.json`
(a test fails when a module is missing). Channels:

| Channel | Who can use the routes | Handlers, jobs, side effects, `api.py` |
|---|---|---|
| `core` | every member; cannot be switched off by configuration | run |
| `ga` | every member | run |
| `beta` | staff + labs + alpha + beta cohorts | run |
| `alpha` | staff + labs + alpha cohorts | run |
| `labs` | staff (admin, moderator) + the labs cohort ("staff and invited testers only") | run |
| `off` | nobody, staff included | do not run (see exceptions) |

Launch manifest: `core` = account, bridge, chatfilter, feed, governance (non-money), groups, integrations, matching,
meet, moderation, notifications, profile, reconcile, requests, search, security, staffaudit, support, tripwire,
waitlist. Everything else is `off`. `chatfilter` and `reconcile` were added after Kimi's matrix; both are core safety
or infrastructure (teen chat filter, engine reconciliation). `waitlist` (the signed-out landing page's sign-up) is core
so its public routes answer, but it is closed until `AGORA_WAITLIST_OPEN=true` (services/agora/modules/waitlist).

**Money modules** (`"money": true`: payments, escrow, lookthenpay) are forced `off` whatever the manifest or the
environment says until `AGORA_PAYMENTS_ACTIVATED=1` (Phase 0 item 1). That flag is set only after the payment
activation gate in Kimi's plan (C1-C5 and H11 closed, legal/provider/security sign-off, rehearsed reconciliation).
Governance does not offer or accept `escrow_fund` votes while escrow is off.

A module whose `requires` entry is off is off too (vault requires seal; the Neutral Ground users require
neutralground; lookthenpay requires escrow and neutralground).

## How it is enforced (server side)

- **Routes** (`core/release_gate.py`, `ReleaseGateMiddleware`): a request to `/v1/<module>/...` that the caller may
  not use gets `404 {"detail": "Not Found"}`, byte for byte what an unknown route gets (same headers, before body
  parsing, so a malformed body gets the same 404). Chosen over 403 `feature_unavailable` because a crafted request
  then learns nothing, not even that the feature exists; clients learn what they may use from `GET /v1/features`.
  A test walks every route of every `off` module (`tests/release/test_enforcement.py`).
  For `labs`/`alpha`/`beta` modules the caller is identified like `get_principal` (same token rules); routes that
  need no sign-in (webhooks, public pages) therefore answer 404 until the module is `ga`.
- **Event handlers** (`core/events.publish`): subscribers in an `off` module are skipped (counted in
  `release.handler_skips`). Exceptions: account lifecycle events (`user.deleted`, `user.banned`, `user.unbanned`,
  `user.deactivated`, `user.reactivated`) reach every module, so deletion and bans cover data in switched-off
  modules; and two protective `group.member_left` handlers (byoagent grant revocation, workspaces device expiry).
  Account erasure calls `user.deleted` handlers directly and is unaffected.
- **Periodic jobs** (`agora/worker.py`): jobs of `off` modules are reported `disabled` and never claimed. The worker
  also leaves them out of its start check.
- **Side effects** (`core/sideeffects.py`): rows whose handler belongs to an `off` module are **held** (pending, no
  attempt counted, retried every 10 minutes, `last_error = "held: module off"`), never run and never dead-lettered.
  An escrow payout queued before a kill therefore does not leave; the money inventory lists held money rows.
- **Cross-module calls** (`release_gate.guard_api`): public functions of a non-core module's `api.py` raise
  `FeatureUnavailable` (403, `{"code": "feature_unavailable", "feature": "<m>"}`) while that module is off. The
  calling feature is already visible to its caller, so naming the missing dependency is safe. Functions named
  `export_user*`, `delete_user*`, `erase_user*`, `revoke*` stay callable (data protection). Core modules never call
  non-core `api.py` functions except export/erasure and the tripwire agent revocation, which are exempt.
- **Data export** (`account.collect_export`) still includes every module's data, on or off.
- **Production refusals**: an unreadable or invalid manifest, an unknown module or channel in the environment, an
  attempt to switch a core module off, or `AGORA_FEATURES_ENABLED=all` stop the API and the worker at start.
  Without a manifest outside production only the launch core runs (fail closed). Fake providers used only by `off`
  modules no longer block production start (they cannot be reached); a fake behind any running module still does.

## Configuration

| Variable | Meaning |
|---|---|
| `AGORA_RELEASE_MANIFEST` | another manifest file (default: the bundled one) |
| `AGORA_FEATURES_ENABLED` | empty or `launch` = the manifest; `all` = everything `ga` (tests, local only); or a list `vault=labs,seal=labs,missingpiece` (bare name = `ga`) |
| `AGORA_FEATURE_<MODULE>` | one module's channel, wins over the list (`AGORA_FEATURE_VAULT=labs`) |
| `AGORA_PAYMENTS_ACTIVATED` | `1` lets money modules leave `off` |
| `AGORA_RELEASE_COHORT_LABS` / `_ALPHA` / `_BETA` | user ids in that cohort (added to the manifest's `cohorts`) |
| `AGORA_FEATURE_COHORT_<MODULE>` | user ids admitted to that one module while it is labs/alpha/beta |
| `AGORA_RELEASE_SHA` | commit shown in the staff manifest (else `git rev-parse HEAD`, else `unknown`) |

Keycloak realm roles `agora-labs`, `agora-alpha`, `agora-beta` also place a member in a cohort (create them in the
realm before use; see docs/NEEDS_HUMAN.md). Values are read from the process environment on every call: changing
them needs a restart of the API and the worker in deployments (that restart is the emergency kill switch; the
tripwire switches remain the instant kill for agents, execution, exports and payments).

Tests: `services/conftest.py` sets `AGORA_FEATURES_ENABLED=all` and `AGORA_PAYMENTS_ACTIVATED=1` by default so the
existing module suites keep testing every module. `tests/release/` tests the launch manifest. Any folder can be run
under the launch manifest: `AGORA_FEATURES_ENABLED=launch pytest tests/<folder>`.

## Endpoints

- `GET /v1/features` (anyone; a token adds cohort features): `{"modules": {"<module>": "<channel>"}, "staff": bool}`,
  only modules the caller may use. Web and mobile build their navigation from it.
- `GET /v1/admin/release` (admin): commit SHA, env, manifest path and mode, payment activation, every module with
  declared and effective channel, reason, running state, provider keys with their mode (`fake` | `real`, from
  `core.config.selected_fakes`), idle providers, cohort sizes (never ids), known blockers
  (`services/agora/release_blockers.md`, packaged with the code), problems, warnings, failed and mounted modules.
- `GET /v1/admin/health` also lists `enabled_modules`.

## Clients

- Web: `src/lib/nav.ts` has the three tiers: five primary workflows (Home, Discover, Requests, Chats, Notifications),
  secondary destinations (Profile, and surveys, secure messages, business, reputation, Connect your AI when enabled),
  account and staff entries. Tools (`src/lib/features.ts`) appear in the sidebar and on `/tools` only when their
  module is enabled, with a Labs/Alpha/Beta label. A non-core screen opened directly shows "Not available yet"
  (`AppShell` route guard, `src/lib/release.ts` maps paths to modules). The mock API serves `/v1/features` with the
  launch core (`setMockFeatures` in tests). The public Front Desk page answers "not found" while frontdesk is off.
- Mobile: the Tools hub lists only tools whose module `GET /v1/features` returns, with the same labels.

## Promoting a feature (one wave)

Order of waves from Kimi's plan: R1 Missing Piece (unpaid, targeted), R2 cross-field introductions, R3 Front Desk,
R4 Paper Rooms, R5 Vault (with seal), R6 free Second Opinion; paid answers, escrow, IP/title, compute/workspaces and
publishing are "later gated" and never promoted by this process alone.

Before each step (`off` -> `labs` -> `alpha` -> `beta` -> `ga`), Kimi's promotion requirements:

1. A named product owner and engineering owner.
2. A single core-loop job and target cohort, not a list of possible uses.
3. Feature flag, server-side entitlement and kill switch: this registry (check `GET /v1/admin/release` after deploy).
4. Automated correctness tests plus real staging/provider evidence where applicable (provider mode `real` in the
   manifest for anything beyond labs; a fake provider is labs-only).
5. Privacy, minor-safety, abuse, accessibility and threat-model review appropriate to the feature.
6. Dashboards for activation, successful outcome, errors, latency, cost, complaints and opt-outs.
7. Support documentation, data-export/deletion behaviour, backup/restore impact and rollback procedure.
8. A timeboxed review with an explicit continue, revise, hold or retire decision.

Registry-specific checks for the review:

- **Background work is global.** Once a module leaves `off`, its handlers, jobs and side effects run for every
  member, not only the cohort. Read its `handlers.py`, `PERIODIC_JOBS` and side-effect kinds: anything that notifies
  or contacts members outside the cohort must be scoped before promotion (e.g. Missing Piece widening pings).
- **Dependencies.** Calls into modules that are still off answer `feature_unavailable`; promote hard dependencies
  first (add them to `requires`) and check `warnings` in the staff manifest.
- **Contact paths.** Features that let one member reach another (securemsg, paper rooms, AI rooms, interviews) must
  pass the teen-safety review of third-pass N2 before labs leaves staff-only data.
- **Money.** Never promoted through this process alone; `AGORA_PAYMENTS_ACTIVATED` needs the payment gate.

How: change the module's `channel` in `release_manifest.json` in a reviewed commit (or, for a temporary labs test,
`AGORA_FEATURE_<MODULE>=labs` on the environment), deploy, confirm in `GET /v1/admin/release`, and record the owner,
cohort and review date in the commit message. Rollback: set it back to `off` and restart; data stays, held side
effects wait, nothing is deleted.

## Money state inventory (Phase 0 item 5)

`python -m agora.ops.money_inventory --out inventory.json` (staff, against the production database) exports, read
only (savepoints rolled back; `SET TRANSACTION READ ONLY` on Postgres): unbalanced or entry-less ledger transactions,
idempotency keys whose stored operation differs from the checkout or group-wallet payout that relied on them (the C1
signature), pending checkouts (outcome unknown) and paid checkouts without their credit, escrow deals that may hold or
move money, milestones in `releasing`, unsettled payouts, deals bound to a vote that is not a passed `escrow_fund` vote,
incomplete erasures and open erasure steps, side-effect dead letters, pending or held money side effects, and dead
event-outbox rows. Ids, states, amounts and times only. Nothing is replayed: reconcile by hand, then decide per row.
Verified on SQLite only (tests/release/test_money_inventory.py); run it against a copy of production first.

## Migration c4e8a1f2b9d3 (age flags): AGORA_AGE_RESET

Migration `c4e8a1f2b9d3` clears the age flags of human accounts whose `adult_confirmed` flag has no `user.age_checked`
proof event (the old bare "I am an adult" claim). Accounts that are checked but not adult are never touched. Events
older than the event retention were purged before 2026-12-07 (since then `user.age_checked` is kept for good), so on
an older database many real adults may lack a proof. If more than `AGORA_AGE_RESET_MAX` (default 20) accounts would
be cleared, the migration refuses to run until an operator chooses: `AGORA_AGE_RESET=skip` (clear none, keep flags)
or `AGORA_AGE_RESET=apply` (clear them; those members redo the one-time age check at next sign-in). Unset the
variable after the migration has run.
