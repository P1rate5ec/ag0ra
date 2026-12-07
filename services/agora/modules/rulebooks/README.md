# rulebooks: group rulebooks for who owns what

**Plainly: a rulebook is an agreement between the members of a group about default ownership shares. It is not
law, not legal advice, and it cannot override the rights of a university, employer or funder (employment
contracts, IP policies, grant terms).** Every response carries `statement` saying so. This is the realistic form
of the "regulation systems" idea (docs/spec/locked-ideas.md, The IP system > Charters).

Feature flag: `AGORA_FLAG_RULEBOOKS=1` (off by default, needs legal review; routes return 404 when off). The
`api.py` functions work regardless so ipregistry can apply an already-adopted rulebook.

## Templates
- `equal`: every current human member gets an equal share.
- `by_contribution`: shares follow counted `ledger.api.contributions_for(subject)` entries (superseded and
  disputed entries are not counted), optional `kind_weights` {kind: int}. An AI agent's entries count for its
  owner (`User.owner_user_id`); agents cannot own anything. No entries: falls back to equal (noted in `notes`).
- `lab_owned`: `lab_name` holds the claim (10000 bps); ledger contributors (or all members) are listed as named
  contributors who must co-sign the title.
- `funder_first`: `funder_name` takes `funder_bps`, the rest is split by contribution; `notice` explains the terms.
Common params: `objection_days` (1..90, default 14), `exit_rule` (`keep_existing` default: a leaver keeps existing
shares and their past ledger entries still count; `existing_only`: keeps existing shares, excluded from future
defaults), `notice`.
Splits use largest remainder with ties broken by user id: exact 10000 and deterministic.

## Flow
1. A member proposes (`governance.api.propose`, action `rulebook_adopt`); adoption and later amendments are group
   votes under the group's charter. The handler (registered in `handlers.py`) activates the rulebook and supersedes
   the previous version.
2. When a group registers a Title without owners (`ipregistry.api.create_title(..., group_id=g, owners=None)`),
   ipregistry calls `rulebooks.api.default_owners` and stores the rulebook id/version/objection deadline on the title.
   Defaults are claims "asserted, not confirmed" until every listed person co-signs.
3. Any group member may object inside the window (`POST /rulebooks/titles/{id}/object`): this records the objection
   and opens a dispute on the title (`ipregistry.api.dispute_title` -> `governance.api.open_dispute`).
4. Exit: on `group.member_left` the active exit rule is recorded.

## Routes (/v1/rulebooks)
- `GET /templates`
- `GET /groups/{gid}` active + history (members only)
- `POST /groups/{gid}/propose` {template, params} (human, member) -> opens the vote
- `GET /groups/{gid}/preview?subject_id=` default owners now (members only)
- `POST /titles/{title_id}/object` {reason} (human, member of the title's group, inside the window)

## api.py
- `default_owners(db, group_id, subject_id=None) -> dict | None` {owners, contributor_ids, rulebook_id, template,
  version, notice, notes, objection_until, statement}
- `active_rulebook(db, group_id) -> dict | None`
- `export_user_data(db, user_id) -> dict`, `delete_user_data(db, user_id)`; `STATEMENT`, `TEMPLATES`

## Events
Publishes `rulebooks.adopted` {group_id, rulebook_id, template, version}. Consumes `user.deleted` (objections and
exits deleted, proposer anonymised) and `group.member_left` (exit recorded).

## Not done
Template texts are not lawyer-drafted. No research-office co-signature workflow yet. Exit rules do not change
existing titles (that would need the leaver's signature); buy-outs are not modelled.
