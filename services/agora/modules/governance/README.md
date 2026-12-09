# governance: charters, votes, dispute ladder

Charters and votes are a group's own rules, not legal documents. Disputes: Agora is not an arbitrator and holds no funds.

## Charters
Templates `standard`, `small_team`, `open_community` (quorum fraction, threshold `simple|two_thirds|unanimous`, duration_hours, plus text rules for membership/voting/credit/money).
A group admin adopts the first charter; later changes are a `change_charter` vote. Groups with no charter use `standard` defaults.

## Votes
Proposal = group + typed `action` + payload. Rules (quorum, threshold, duration) are snapshotted from the charter at opening, as is the electorate (human members only; one member one vote; `require_human` on the route).
Quorum = share of eligible voters who voted (abstain counts). simple: yes > no; two_thirds: yes >= 2/3 of yes+no; unanimous: every eligible voter votes yes. Closes early when everyone voted, else at the deadline via `close_due_votes(db, now)`
(no scheduler yet: also run lazily on proposal GET/list/vote and `POST /v1/governance/admin/close-due`; a worker should call `api.close_due_votes` periodically). Running totals are hidden while a vote is open.
Built-in actions: `admit_member` {user_id}, `change_charter` {template, rules}, `custom` (record only), `dispute_step1`. Other modules register theirs (e.g. `spend_wallet`, `release_escrow`, `upload_rules`). Escrow registers `escrow_fund` (payload = the deal's exact funding terms; the only vote that can fund a group deal, once).
A failing handler is logged and recorded in `handler_result.error`; the vote result stands.

## Disputes
`open_dispute` -> step 1 group vote (if `group_id`, all parties must be members) -> if it fails (or no group) step 2: neutral mediator from the volunteer pool
(excluded: parties, anyone sharing a group with a party, connected (`requests.api.are_connected`) or blocked (`moderation.api.is_blocked`), if those modules exist; least loaded wins; stays `awaiting_mediator` until a fit volunteer exists).
Mediator keeps private notes (visible only to them), proposes a resolution, every party accepts or rejects. All accept = resolved. Any reject: money disputes -> step 3 `arbitration_referred` (record only), else `unresolved`.

## Routes (`/v1/governance`)
GET `/charter-templates`; GET/POST `/groups/{gid}/charter`; GET/POST `/groups/{gid}/proposals`; GET `/proposals/{id}`; POST `/proposals/{id}/vote` {choice};
POST `/admin/close-due` (admin); POST/GET `/disputes`; GET `/disputes/{id}`; PUT `/mediators/me`; GET `/mediation`; POST/GET `/disputes/{id}/notes` (mediator only);
POST `/disputes/{id}/resolution` (mediator); POST `/disputes/{id}/respond` {accept}.

## api.py
`propose(db, group_id, proposer_id, action, payload, title) -> dict`, `register_action(action, handler(db, proposal_dict) -> dict|None)`, `vote_result(db, proposal_id) -> dict` (includes the frozen `payload`),
`close_due_votes(db, now=None) -> list[str]`, `charter_rules(db, group_id)`, `open_dispute(db, opened_by, subject_kind, subject_id, parties, statement, group_id=None, money=False) -> dict`,
`dispute_status(db, dispute_id) -> dict`, `export_user_data(db, user_id)`.
Handlers are in-process registrations made at import: a module must import-register at startup (e.g. in its `handlers.py`) for its action to exist.

## Events
Publishes `governance.vote_closed` {proposal_id, group_id, action, passed}, `governance.dispute_resolved` {dispute_id, resolved, outcome, subject_kind, subject_id},
`governance.proposal_opened`, `governance.charter_adopted`, `governance.dispute_opened`, `governance.dispute_escalated`. Consumes its own `governance.vote_closed` (dispute step 1).
Stubbed: arbitration provider integration (human decision), mediator training/vetting, vote scheduler.
