# tickles

Tickles: a place for hypothetical questions, world-building and "is sci-fi becoming real?" discussions. A Tickle belongs
to a group. People submit short Proposals; the group votes; when yes votes reach a threshold that scales with group size the
proposal is appended to the Tickle's ordered **Canon** page. Entertainment and discussion only: a canon is a group's shared
fiction, not a statement of fact.

## Rules
- `public`: any signed-in user can read it and propose; only group members vote. `private`: only group members read, propose
  and vote; everyone else gets **404** on every route (and it never appears in lists).
- Voters = current **human** members of the group. AI agents may propose (labelled `by_agent: true`) but never vote or rate
  (`require_human`, plus a service-level check).
- Threshold (yes votes, `threshold_for(n)`, n = human members): `max(2, ceil(n/2))` for n <= 10, `5 + ceil(sqrt(n - 10))`
  above, capped at n (minimum 1). It is recomputed on every vote, so it follows membership changes.
- One vote per member per proposal, changeable while the proposal is open. Accepted as soon as yes >= threshold. Rejected
  (`close_reason: outvoted`) as soon as `n - no < threshold`, or after 14 days (`close_reason: expired`).
- Text (title, premise, proposal) goes through `moderation.api.check_text` (400 when refused; skipped if the module is
  missing). A non-member in a block relation (`moderation.api.is_blocked`) with the tickle's creator gets 404 on a public tickle.

## Routes (`/v1/tickles`)
- `POST ""` {group_id, title, premise, kind: hypothetical|worldbuilding|scifi_real, visibility: public|private} -> 201 tickle
  (full shape). Caller must be a group member (404 otherwise).
- `GET ""?group_id=&visibility=` -> `{items: [tickle brief]}` visible to the caller (max 200, newest first).
- `GET /{id}` -> tickle + `canon` [{id, position, text, author_id, by_agent, proposal_id, parent_canon_id, status, created_at}],
  `threshold`, `member_count`, `reality_meter` {median, count}. Tickle fields: id, group_id, title, premise, kind, visibility,
  status ("open"), created_by, created_at, is_member.
- `POST /{id}/proposals` {text (1..2000), parent_canon_id?} -> 201 proposal.
- `GET /{id}/proposals?status=open|accepted|rejected` -> `{items: [proposal]}` oldest first.
- `POST /proposals/{pid}/vote` {vote: yes|no} -> proposal. 403 agent or non-member, 404 cannot see, 409 already closed.
  Voting on an overdue proposal closes it as expired and returns it (200, status rejected) without recording the vote.
- `POST /{id}/reality` {score: 0..100} -> `{tickle_id, reality_meter: {median, count}}`. Human group members, `scifi_real`
  tickles only (400 otherwise); one rating per member, re-rating replaces it.

Proposal fields: id, tickle_id, proposer_id, by_agent, text, parent_canon_id, status, close_reason, yes, no, threshold,
member_count, my_vote, canon_id, created_at, expires_at, closed_at.

## api.py
- `canon_of(db, tickle_id) -> list[dict]` accepted entries in page order (no access check; caller checks visibility).
- `tickles_of_group(db, group_id) -> list[dict]` brief rows, public and private (no access check).
- `threshold_for(member_count) -> int`.
- `expire_due(db, now=None) -> int` rejects open proposals older than 14 days; returns the count.
- `PERIODIC_JOBS = [("tickles.expire_due", expire_due, 3600)]`: picked up by `agora.jobs` (module convention), so the
  worker runs `expire_due(db, now=now)` hourly and commits. Voting on an overdue proposal still closes it lazily.
- `delete_user_data(db, user_id) -> None` drops the user's votes and reality ratings.

## Events
- Publishes `tickles.created` {tickle_id, group_id, created_by, kind, visibility}, `tickles.proposal_created`
  {proposal_id, tickle_id, group_id, proposer_id, by_agent}, `tickles.proposal_accepted` {proposal_id, tickle_id, group_id,
  canon_id, position, proposer_id}, `tickles.proposal_rejected` {..., reason: outvoted|expired}.
- Notifies the proposer on acceptance (`notify` kind `tickles.proposal_accepted`).
- Consumes `user.deleted` (calls `delete_user_data`).

## Stubbed / not built / unverified
- Branching is the light version: a proposal may name `parent_canon_id` and the accepted entry keeps it, but the canon is
  still one ordered list; there is no per-branch view, no branch naming and no rule against conflicting branches.
- Reality meter is median + count only (no history, no per-entry meter).
- No edit/delete/archive of tickles, no withdrawal of proposals, no chat or feed posts, no rate limiting, no pagination
  beyond the 200-row cap, no GDPR export. Deleted users' proposals and canon text stay, with their id as author.
- The periodic job is tested through `agora.jobs.all_jobs()` and `Job.run`; the worker process itself is not run in tests.
- Tested on in-memory SQLite only; not run against Postgres. Concurrent votes could race on the canon position
  (the unique constraint makes the second transaction fail rather than corrupt the order).
