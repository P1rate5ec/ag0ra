# ipregistry: sealed records of who made what and when (Trail / Title / Terms)

Spec: "Escrow, IP registry and governance" > IP registry. Any idea, dataset, code release or result can get a
sealed, timestamped record: title, description, kind, content hash (a hash-only seal via `seal.api.seal_hash`),
license, contributors with roles (linked to the contribution ledger by id), and visibility.

**Every response and export carries `statement`:** "This record is evidence of who made what and when (a content
fingerprint with a timestamp). It is not a patent, not an official copyright registration, and not legal advice."

- kinds: `idea | dataset | code | result`
- licenses: `CC-BY-4.0` (alias `CC-BY`), `CC0-1.0` (alias `CC0`), `MIT`, `Apache-2.0`, `custom` (needs `license_text`)
- visibility: `private` (owner + listed contributors), `group` (members of `group_id`; owner must be a member),
  `public` (any signed-in user)
- contributors: `[{"user_id"?, "name", "roles": [...], "ledger_contribution_ids": [...]}]` (CRediT role names suggested)
- ledger link: set `ledger_subject_kind`/`ledger_subject_id`; responses with `include_ledger` call
  `ledger.api.contributions_for(db, kind, id)` lazily (filtered to the listed `ledger_contribution_ids` when any)
  and return `[]` if the ledger is unavailable.

## Routes (under /v1)
- `POST /ipregistry/records` (human) {kind, title, description, sha256, license, license_text?, contributors,
  visibility, group_id?, ledger_subject_kind?, ledger_subject_id?}
- `GET /ipregistry/records` own records
- `GET /ipregistry/records/{id}` if visible (else 404), includes ledger contributions
- `PATCH /ipregistry/records/{id}/visibility` (owner, human) {visibility, group_id?}
- `GET /ipregistry/records/{id}/export` owner or listed contributor: attorney bundle
  `{format: "agora-ip-record/v1", statement, purpose, record, proof (seal proof bundle), how_to_verify}`
- `GET /ipregistry/public?limit=` public records
- `GET /ipregistry/groups/{group_id}` group/public records of a group (members only)

## api.py
- `register(db, owner_id, kind, title, sha256_hex, license, contributors, meta=None) -> dict`
  (`meta` may carry description, visibility, group_id, license_text, ledger_subject_kind, ledger_subject_id;
  raises ValueError / PermissionError)
- `get_record(db, record_id, viewer_id=None) -> dict | None` (visibility enforced)
- `records_for_hash(db, sha256_hex, viewer_id=None) -> list[dict]`
- `export_bundle(db, record_id) -> dict | None` (no access check: caller checks)
- `export_user_data(db, user_id) -> dict`, `delete_user_data(db, user_id)`
- `STATEMENT`

## Events
Publishes `ipregistry.registered` {record_id, owner_id, kind, visibility, seal_id}. Consumes `user.deleted`:
deletes the user's own records (the bare seal hash stays in the seal log), and in other records replaces the
user with "(deleted account)" so the contribution role remains truthful.

## Wave 2: Trail, Title, Terms (docs/spec/locked-ideas.md, The IP system)
The IP system records claims and evidence and attaches licences. **It never decides who owns something.** Title
pages carry `statement`: records claims, does not settle ownership, not a patent or official copyright
registration, not legal advice, cannot override a university's, employer's or funder's rights.
Routes are behind `AGORA_FLAG_IP_TITLES=1` (off by default: legal review); the `api.py` functions always work.

- **Title** (`ipregistry_titles`): one page per `dataset | model | code | analysis`: fingerprint (hash-only seal),
  owners `[{user_id|None, name, share_bps, basis, role}]` summing to exactly 10000 bps, `ownership_basis`,
  `contributor_ids`, provenance (`derived_from` edges to other Titles or external sources with licence, evidence,
  consent_ref), status `asserted` (shown "asserted, not confirmed") until every listed human owner and contributor
  co-signs -> `confirmed`; `disputed` via `governance.api.open_dispute`; transfer history. With `group_id` and no
  owners, defaults come from the group's active rulebook (`rulebooks.api.default_owners`).
- **Terms** (`ipregistry_terms`): catalogue `CC-BY-4.0, CC-BY-NC-4.0, CC0-1.0, MIT, Apache-2.0, research-only,
  commercial-field (needs field_of_use), custom (needs text; properties unknown unless declared)` with properties
  commercial / derivatives / share_alike / attribution / research_only / field_of_use / expires_on. Attach or replace
  with versioning (one active); each version is hashed together with the item fingerprint and sealed. Terms travel
  through transfers.
- **Trail**: `trail_for` merges seals, ledger entries (`ledger.api.contributions_for` on meta `ledger_subject_id`),
  vault timestamps (`vault.api.entry_seal_id` for meta `vault_entry_ids`; never content) and registry events, sorted
  by time; `export_trail` adds seal proof bundles.
- **Foreign ids are not permissions**: `vault_entry_ids` must all be the creator's own vault entries
  (`vault.api.entry_owner_id`; a view-only share does not count). Otherwise creating the Title or record is refused
  (403, same message for unknown and foreign ids) and the trail skips any stored entry the creator does not own.
  Ledger entries appear (trail and a record's `ledger_contributions`) only for groups the item's creator belongs to.

Title routes (under /v1/ipregistry, flag on): `GET /licences`; `POST /titles` {item_kind, title, sha256, owners?,
group_id?, contributor_ids, ownership_basis, ledger_subject_id?, vault_entry_ids, visibility} (human);
`GET /titles/{id}` (creator, owners, contributors, group members, or public); `POST /titles/{id}/cosign` (listed
person); `POST /titles/{id}/dispute` {statement}; `POST /titles/{id}/derived-from` (owner) {parent_title_id |
external, licence, evidence, consent_ref}; `POST /titles/{id}/terms` (owner) {licence_key, field_of_use?,
expires_on?, custom_text?, declared?}; `GET /titles/{id}/history`; `GET /items/{id}/trail`; `GET /items/{id}/trail/export`.

New api.py: `create_title(db, created_by, item_kind, title, sha256_hex, owners=None, group_id=None, meta=None)`,
`get_title(db, item_id, viewer_id=None)`, `cosign_title(db, item_id, user_id)`, `dispute_title(db, item_id, user_id,
statement)`, `add_derived_from(db, item_id, actor_id, parent_item_id=None, external=None, licence=None, evidence=None,
consent_ref=None)`, `provenance(db, item_id)`, `attach_terms(db, item_id, actor_id, licence_key, field_of_use=None,
expires_on=None, custom_text=None, declared=None)`, `active_terms(db, item_id)`, `record_transfer(db, item_id,
from_owner, to_owner, deal_id, terms_id) -> dict` (escrow calls it on completion: from_owner's whole share moves),
`terms_conflicts(parent_terms, intended_use) -> list[str]` (codes: missing_licence, unknown_properties, expired,
research_only, non_commercial, field_of_use, no_derivatives, share_alike, attribution), `trail_for(db, item_id)`,
`export_trail(db, item_id)`, `licence_properties(key, field_of_use=None, expires_on=None)`, `normalize_use(use)`,
`LICENCE_CATALOGUE`, `TITLE_STATEMENT`. ValueError on bad input / unknown title.
Events added: `ipregistry.title_created`, `ipregistry.transferred`. `user.deleted`: the person is anonymised in
titles ("(deleted account)" keeps their share truthful), event actor ids cleared.

## Stubbed / not done
No research-office extra signature for institutional titles yet, no partial-share transfers, no signing of the export by the server, no DOI minting, no search beyond list/hash lookup. Legal wording needs
review (docs/NEEDS_HUMAN.md).
