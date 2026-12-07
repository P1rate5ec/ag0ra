# outsidetesters: Outside Testers

Verified outside specialists try to fault a model in a sealed room; findings are sealed (timestamped) on
submission and paid from a bounty on acceptance. **Correctness testing only**: hazardous biological, chemical,
radiological/nuclear and offensive-cyber content is excluded (programme domains are a fixed safe list, and every
programme text and finding passes a hazard screen).

**Feature flag** `AGORA_FLAG_OUTSIDE_TESTERS` (default off): bounties, coordinated disclosure and tester agreements
need legal review. When off every route returns 404 `{"detail": "feature not enabled"}`.

## Flow
1. **Programme** (human admin of the owner group): model label, domain (`factual_correctness`, `reasoning`,
   `calculation`, `citation_accuracy`, `instruction_following`, `bias_fairness`, `privacy_leakage`, `robustness`),
   field, scope, rules of engagement, what counts as a finding, fixed severity scale (low/medium/high/critical),
   bounty table in minor units, a **named independent arbiter** (not in the owner group), disclosure days (default 90).
2. **Vetting**: tester agrees to the rules; needs verified evidence (papers in the field via `integrations.works_for`,
   or profile badges `field:<field>` / `security:verified`); owner group members and blocked users cannot join;
   an owner admin approves.
3. **Sealed-room sessions** via the `SealedRoom` interface (`room.py`, fake only).
4. **Findings**: hazard-screened, SHA-256 sealed with `seal.api.seal_hash` (priority), deduplicated by embedding
   similarity (>= 0.9 cosine to an earlier non-rejected finding -> `duplicate`, earliest wins). Visible only to the
   tester, the owner group and the arbiter.
5. **Triage** (owner admin): accept (final severity) / reject / duplicate. Acceptance sets the payout from the
   bounty table and creates a sandbox `escrow` deal (owner group -> tester, `both_sign_off`): payment on
   acceptance, Agora never holds funds; the programme arbiter is nominated on the deal via
   `escrow.api.nominate_arbiter` when available. Starts the **disclosure timer**.
6. **Disputes**: the tester opens a `governance` dispute (money=True, parties tester/owner/arbiter); only the named
   arbiter decides via `/arbitrate`.
7. **Public**: `GET /programmes/{id}/badge` ("Tested by N verified specialists", counts only) and
   `/disclosures` (title + severity of accepted findings whose timer elapsed).

## Routes (`/v1/outsidetesters/programmes`)
`POST /`, `GET /{id}`, `POST /{id}/enroll`, `GET /{id}/enrollments`, `POST /{id}/enrollments/{eid}/vet`,
`POST /{id}/sessions`, `POST /{id}/sessions/{sid}/close`, `POST|GET /{id}/findings`,
`POST /{id}/findings/{fid}/triage|dispute|arbitrate`, `GET /{id}/badge`, `GET /{id}/disclosures`.

## api.py
`badge(db, programme_id) -> dict | None`, `hazard_reasons(text) -> list[str]`, `export_user_data(db, user_id)`,
`delete_user_data(db, user_id)`.

## Events
Publishes `outsidetesters.programme_opened`, `outsidetesters.finding_submitted`, `outsidetesters.finding_accepted`
{programme_id, finding_id, tester_id, payout_minor}. Consumes `user.deleted`.

## Stubbed / limits
Real sealed room; the keyword hazard screen is a backstop, not a classifier (human review still needed); findings
are not yet turned into House Exam items or shared tests; bounty pool funding up front is not modelled.
