# ledger: collaboration agreement + contribution ledger

Plain-language, versioned collaboration agreements and an append-only contribution ledger that exports CRediT author roles.
**Not legal advice**: an agreement here is a shared statement of intent; it may not be a legally binding contract.

## Agreement
Status `draft -> proposed -> active -> amended -> ended`. Every human party (all human group members at proposal time) signs each
version (`require_human`); when the last signature lands the version is sealed lazily via `seal.api.seal_payload(db, owner_id, payload, kind, meta)`
(kind `collaboration_agreement`); if seal is missing or fails, a local SHA-256 is stored. Editing an active agreement = `amend` (new draft version);
the old version stays in force until the new one is fully signed. Any party can `end` it.

## Routes (`/v1/ledger`)
GET `/agreements/template`; POST `/agreements`; GET `/groups/{gid}/agreements`; GET/PATCH `/agreements/{id}`; POST `/agreements/{id}/{amend,propose,withdraw,sign,end}`;
POST `/contributions`; GET `/groups/{gid}/contributions?subject_id=&user_id=`; GET `/groups/{gid}/summary`; POST `/contributions/{id}/review` (confirm|dispute);
GET `/groups/{gid}/credit/{subject_id}` (CRediT JSON); GET `/groups/{gid}/credit-mapping`; PUT `/groups/{gid}/credit-mapping/{kind}` (group admin).
All routes require group membership.

## Ledger
Kinds: idea, data, code, writing, analysis, review, funding, supervision, other. Entries are never edited: a correction is a new entry with `corrects_id`
(old one becomes `superseded`). Status: unconfirmed / confirmed / disputed (disputes >= confirms). CRediT export leaves out disputed and superseded entries; roles per entry
come from the group mapping (defaults in `credit.DEFAULT_MAPPING`) or a per-entry `credit_roles` override. Author order = active agreement's authorship order, then most contributions.

## api.py
- `log_contribution(db, group_id, subject_id, user_id, kind, description, links=None, hashes=None, on=None) -> dict`
- `contributions_for(db, subject_kind, subject_id) -> list[dict]`
- `credit_statement(db, group_id, subject_id) -> {"authors": [...], "statement": str, "roles": {role: [names]}, ...}`
- `authorship_order(db, group_id) -> list[user_id]`
- `export_user_data(db, user_id) -> dict`

## Events
Publishes `ledger.agreement_proposed`, `ledger.agreement_active`, `ledger.agreement_ended`, `ledger.contribution_logged`, `ledger.contribution_disputed`. Consumes none.
Stubbed: PDF/DOCX export of the agreement; seal integration untested against the real seal module.
