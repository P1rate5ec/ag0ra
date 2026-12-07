# pilotmatch

A tool maker asks for N labs (default 5) to trial an AI tool within a window; opted-in groups matched by field/method fit
get an invite; a lab admin accepts the terms and a pilot agreement is recorded. Not legal advice.

- Pilot: tool description, field, method, requirements, time needed, offers (`free_access`, `coauthorship`, `payment_minor`, `support`),
  data terms (`where_data_stays`, `evaluation`: none|score|neutral_ground), `target_labs`, window. Statuses draft/open/closed.
- Matching (`service.match`): groups that opted in (`PUT /groups/{id}/optin`, group admin; `monthly_cap` default 2 invites per calendar month),
  scored by token overlap of the pilot text with the group name/description plus a boost from `matching.api.search_people` (lazy, optional).
  Excludes groups the maker belongs to and groups with an admin blocked by/blocking the maker (`moderation.api.is_blocked`).
  Re-calling `open` refills declined slots.
- Accept (`require_human`, group admin, `accept_terms: true`): records an agreement snapshot with SHA-256 in the invite. If `payment_minor > 0` a draft
  escrow deal (buyer = maker, seller = accepting admin, sandbox) is created via `escrow.api.create_deal`; Agora moves no money. The ledger agreement
  template is group-internal, so it is not used (assumption logged).
- Privacy: maker sees counts, and a lab's group name only after acceptance; never member ids; there is no maker-to-lab messaging route. Check-ins
  (on_track|blocked|done, hours, note) are visible to the maker and the lab. Feedback (worked|partly|did_not, time saved, blockers) is private to maker
  and lab unless the lab sets `publish_verdict` with a <=400 char verdict, which then appears in `GET /pilots/{id}/verdicts`.

Routes (`/v1/pilotmatch`): `PUT|GET /groups/{gid}/optin`, `POST /pilots`, `GET /pilots/mine`, `GET /pilots/{id}`, `POST /pilots/{id}/open|close`,
`GET /pilots/{id}/verdicts`, `GET /inbox`, `GET /invites/{id}`, `POST /invites/{id}/accept|decline`, `POST|GET /invites/{id}/checkins`, `POST|GET /invites/{id}/feedback`.

`api.py`: `export_user_data(db, user_id)`, `delete_user_data(db, user_id)`. Events published: `pilotmatch.accepted`. Consumes `user.deleted`.
Notifications: `pilotmatch.invite|accepted|checkin|feedback`. Stubbed: no scheduler for window expiry or reminders.
