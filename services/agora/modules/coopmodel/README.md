# coopmodel

Small labs pool data under joint control and co-own the resulting model. **This is an agreement between member groups, not a
legal entity, and needs legal review before use** (see `docs/NEEDS_HUMAN.md`). Not legal advice. Agora holds no data and moves no money.

Feature flag: `AGORA_FLAG_COOPMODEL=1` (default off; routes return 404 `{"detail": "feature not enabled"}`).

## Model
- Co-op: member groups (one representative each), purpose, base model, rulebook, training location (`workspace` | `neutral_ground`, interface only:
  `location.TrainingLocation`, fake provided). A council `Group` (kind `coop`, one rep per member group) is the voting body in `governance`.
- Rulebook: `voting_weights` (`equal` | `contribution`), `ownership_basis` (`equal` | `contribution`, how a model version's shares are split),
  `exit` {`notice_days`, `data_policy` (`exclude_from_future` | `purge_request`), `retain_released_shares`}, `licence`/`licence_text`,
  `revenue_split_bps.reserve` (kept by the co-op; the rest follows ownership shares).
- Contributions are dataset descriptors + SHA-256 (+ `weight` units such as records); hash sealed with `seal.api.seal_hash`. No data passes through Agora.
- Decisions: `POST /coops/{id}/proposals` opens a `governance.api.propose` vote in the council group with action `coopmodel_<admit_member|start_round|release_model|license_outsider|distribute_revenue>`.
  Vote through `/v1/governance/proposals/{id}/vote`. Handlers refuse proposals from any other group. With `voting_weights=contribution` the handler additionally
  checks a contribution-weighted tally (governance itself counts one rep one vote; both must pass).
- Ownership register per model version: basis points summing to exactly 10000 (largest-remainder, deterministic; `calc.py`). Release registers the
  version in `ipregistry.api.register` (kind `result`, contributors carry `co-owner N bps`) when available.
- Revenue: statement only (`distribute_revenue` vote or `/revenue/preview`): reserve + per-group lines sum exactly to the amount. Payout goes through payments/escrow sandbox, never here.
- Exit (`POST /coops/{id}/leave`): member leaves council, its contributions are withdrawn from future rounds; released versions keep its share unless
  `retain_released_shares=false` (then redistributed pro rata and logged in `register_history`); unreleased versions are always redistributed.

Routes (`/v1/coopmodel`): `POST /coops`, `GET /coops/mine`, `GET /coops/{id}`, `POST|GET /coops/{id}/applications`, `POST /coops/{id}/proposals`,
`POST|GET /coops/{id}/contributions`, `POST /contributions/{id}/withdraw`, `GET /coops/{id}/rounds`, `POST /rounds/{id}/complete` {model_sha256},
`GET /coops/{id}/versions`, `GET /coops/{id}/licenses`, `POST /coops/{id}/revenue/preview`, `GET /coops/{id}/statements`, `POST /coops/{id}/leave`.

`api.py`: `ownership(db, version_id)`, `revenue_statement(db, version_id, amount_minor)`, `export_user_data`, `delete_user_data`.
Events: publishes `coopmodel.member_admitted|released|member_left`; consumes `user.deleted`.
Stubbed: training location is a fake (no real job runs); no dissolution flow; uses `governance.models.GovVote` read-only for the weighted tally.
