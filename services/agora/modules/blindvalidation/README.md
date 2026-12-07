# blindvalidation — Blind Validation

An AI team pays a real lab to test its prediction. The prediction is sealed before the experiment; the lab's
result is sealed before the lab ever sees the prediction; both open together once both are in.
Source: `docs/spec/locked-ideas.md` → "Features built on escrow and IP" #2. It is a paid job with an audit trail,
not a prediction game.

**Payment rule:** the lab is paid on **valid submission** of a result that follows the agreed protocol (right
protocol hash, before the deadline, funded deal), **never on whether the prediction was right**. Mechanically the
escrow milestone's check is `seal_unsealed` on the prediction seal, which this module releases only when a valid
result arrives and both seals open together.

**Feature flag:** `AGORA_FLAG_BLINDVALIDATION=1` (off by default). Universities often require formal service
agreements: legal review of the terms needed before launch.

## Flow and routes (`/v1/blindvalidation`)
| Step | Route | Who |
|---|---|---|
| create | `POST /studies {title, field, price_minor, currency, result_deadline?}` | team (human) |
| seal prediction | `POST /studies/{id}/prediction {payload_b64}` → `seal.api.seal_payload` (all_of [team]) | team |
| match lab | `POST /studies/{id}/lab {lab_id}` — conflict check: connection, shared group, shared co-authors (`integrations.api.coauthor_keys`), block | team |
| lab accepts | `POST /studies/{id}/lab/accept` | lab |
| protocol | `POST /studies/{id}/protocol {payload_b64}` (sealed, timestamped); `GET .../protocol` both read it | team / both |
| agree | `POST /studies/{id}/protocol/agree` → escrow deal created (team buyer, lab seller), lab signs | lab |
| fund | `POST /studies/{id}/fund` → team signs, card checkout ("payment on acceptance") | team |
| result | `POST /studies/{id}/result {payload_b64, protocol_sha256}` → result sealed (all_of [lab, team]); both seals released in one savepoint; payment released; outcome record sealed | lab |
| read | `GET /studies/{id}`, `GET /studies/{id}/opened` (only after opening) | team, lab |
| publish | `POST /studies/{id}/publish` (needs both); `GET /public/{id}` | team + lab / anyone signed in |

Outsiders get 404 on every study route.

## api.py
- `study_status(db, study_id) -> dict` (no permission check), `lab_conflicts(db, team_id, lab_id) -> list[str]`,
  `delete_user_data(db, user_id)`, `PAYMENT_RULE`.

## Events
Publishes `blindvalidation.created|prediction_sealed|lab_invited|lab_accepted|protocol_sealed|protocol_agreed|opened|published`.
Consumes `user.deleted`.

## Limits / stubbed
- Lab matching is by invitation (no expert search yet); "verified lab" status is not checked.
- Seals are server-encrypted (not end-to-end). The team is an approver of its own prediction seal, so it could
  reveal it early through the seal routes; that only hurts the team.
- Experiments failing for mundane reasons: handled by the escrow dispute/arbiter path, not here.
