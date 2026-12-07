# cleantitle: Clean Title

Shows what a model (or any Title) was declared to be built from and flags conflicts for an intended use, such as
research-only data inside a commercial model. Spec: docs/spec/locked-ideas.md, Features built on escrow and IP > 3.

**It reports what was declared. It cannot detect undeclared training data or false declarations.** Every report
says so and says it is not legal advice, not a patent or copyright registration, and does not decide ownership.

Feature flag: `AGORA_FLAG_CLEANTITLE=1` (off by default; wording needs legal review). `api.check` works regardless.

## How it works
Breadth-first walk of `ipregistry.api.provenance` (derived_from edges) from the Title, cycle-safe (visited set),
depth-limited (8; deeper edges give `depth_limit_reached`), at most 500 nodes. For each edge it collects the
upstream item (Title or external source) and its Terms and runs `ipregistry.api.terms_conflicts` against the use.
Finding codes (each carries the `edge` that caused it, the `upstream` item and `depth`):
- conflicts: `research_only`, `non_commercial`, `field_of_use`, `no_derivatives`, `expired`, `disputed_upstream`,
  `missing_licence` (commercial/redistribution)
- warnings: `share_alike`, `unknown_properties` (custom text), `missing_consent_record` (dataset edge without
  `consent_ref`), `unverified_upstream_claim` (upstream title "asserted, not confirmed"), `unknown_external_source`
  (no URL, no evidence), `depth_limit_reached`, `missing_licence_research`
- info: `attribution`
Status: `conflicts` if any conflict, else `warnings` if any warning, else `clean`. The report JSON is hashed
(SHA-256) and sealed with `seal.api.seal_hash`; it can be attached to an escrow Deal Card.
Upstream titles the viewer cannot see show as "(private upstream item)" in route responses.

## Routes (/v1/cleantitle)
- `POST /check` {item_id, purpose: research|commercial|redistribution, field?, on?, derivative?} (viewer of the title)
- `GET /reports/{id}` (requester or viewer of the title)
- `GET /items/{item_id}/reports`
- `POST /reports/{id}/attach` {deal_id} (human requester who is a party of the deal per `escrow.api.deal_status`)

## api.py
- `check(db, item_id, intended_use, actor_id=None, deal_id=None) -> dict` (LookupError unknown title; no access check)
- `get_report(db, report_id) -> dict | None`, `reports_for_deal(db, deal_id) -> list[dict]`
- `export_user_data(db, user_id)`, `delete_user_data(db, user_id)`; `STATEMENT`

## Events
Publishes `cleantitle.checked` {report_id, title_id, status, deal_id}, `cleantitle.report_attached`
{report_id, deal_id, status, seal_id} (escrow may subscribe to show it on the Deal Card). Consumes `user.deleted`
(requester link removed; reports kept because deals may rely on them).

## Not done
No re-check on upstream changes; no consent-record verification (only whether one is linked).
