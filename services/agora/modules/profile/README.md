# profile

Source of truth for who a person is: research profile, per-field visibility, agent-shareable flags, onboarding
progress, and an optional verified pen-name persona.

## Routes (under /v1/profile)
- `GET /onboarding`, `PUT /onboarding` `{step, data, skip}`: steps `basics, research, goals, open, links` (links optional); returns steps, `next_step`, `completeness`.
- Short onboarding (Kimi V1 phase 2 item 9, `onboarding.py`): three chapters saved independently on the server, so
  a member resumes after a reload or a new sign-in. `PUT /onboarding/chapter/{you|intent|connect}` `{data, skip}`
  (only that chapter's fields: you = display_name, bio, fields, methods, topics, career_stage; intent = goals,
  open_questions, availability; connect = visibility, agent_shareable, links), `POST /onboarding/finish`,
  `POST /onboarding/later` ("I'll finish this later"), `POST /onboarding/preview` `{visibility?}` -> what a signed-out
  visitor, any member, a group member, a follower and a connection see (same filter as `visible_profile`; unsaved
  visibility choices applied, nothing saved). `GET /onboarding` adds `chapters`, `resume_chapter`, `finished`,
  `deferred`, `minimum_met`, `needs_onboarding` (web gate); `completed` is also true after `finish` (mobile gate).
- `GET /me`, `PATCH /me`: full own profile incl. `visibility` and `agent_shareable` maps. Writes need a human (`require_human`).
- `GET /{user_id}`: filtered by viewer (public / followers = viewer follows owner on Mastodon, or connected / matches = `requests.api.are_connected` / private). 404 if blocked or missing.
- `GET /taxonomy?kind=fields|methods|topics|career_stages|goals&q=`: seeded in `data/taxonomy.json` (free text is still allowed).
- `GET/PUT /persona`, `POST /persona/{user_id}/verify-career` (moderator): pen name + badges.

Younger members (`moderation.api.is_minor`): every field defaults to `matches` (connections), and `visible_profile` returns None to signed-out viewers; explicit choices are kept.
Defaults (adults; see `DEFAULT_VISIBILITY`, older line kept): everything public except `open_questions` and `availability` (matches). Agent may share a field if `agent_shareable[field]` is true; default = the field is public.

## api.py
- `get_profile(db, user_id) -> dict | None` raw profile, internal use
- `profile_text(db, user_id) -> str` embedding text; private fields excluded
- `visible_profile(db, user_id, viewer_id) -> dict | None`
- `agent_profile(db, user_id) -> dict | None` only agent-shareable fields
- `persona_for(db, user_id) -> {persona_id, pen_name, badges, is_pseudonym} | None` never contains user_id or real name
- `export_user_data(db, user_id) -> dict`

## Events
Publishes `profile.updated {user_id}`. Consumes `user.deleted {user_id}` (erases profile and persona).
On change, public name/bio/fields/methods/topics are mirrored via the chat bridge (`full_name, bio, research`) and social bridge (`display_name, note, fields`).

## Pseudonym badges
`orcid`: shown if the user has an ORCID from sign-in. `career` / `industry` ("Postdoc, physics"): shown only after a moderator sets `career_verified`; text derived live from career_stage and first field. The user chooses which badges to show.

## Stubbed / notes
Bridge field keys are assumed (see docs/ASSUMPTIONS.md). Bio and open questions are screened with `moderation.api.check_text` if present.

## Engine mirror and matching inputs (third-pass audit N4, N13)
- `mirror.py`: after commit (side-effect kind `profile.mirror`, keyed per member) the chat and feed profiles get EVERY
  mirrored key, blank when not public, so making a field private clears it there. Job `profile.reconcile_mirrors`
  (hourly, 200 members a run, each member about once a day) re-sends to correct engines that missed an update.
- api: `matchable_profile(db, uid)` (fields not marked private), `hidden_from_matching(db, uid)` (every research field
  private), `public_profile_text(db, uid)` (what a signed-out stranger may see). `profile_text` leaves out private fields.
