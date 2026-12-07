# proam: Pro-Am Bridge (skilled hobbyists take on scientists' observation and build requests, with credit)

Hobbyist profiles (skills, equipment, **coarse** region, record), scientist requests with exact specs and data format, rule-checked for
hazards / human subjects / protected species, claim -> assign -> submit -> accept flow, credit on acceptance, simple quality tiers.
No leaderboards or rankings of people. Not legal advice; paid work uses the sandbox escrow module (Agora never holds funds).

## Routes (`/v1/proam`)
- `PUT/GET /profile`, `GET /profiles/{user_id}` (hidden if `visible=false` or blocked). Equipment kinds: telescope, microscope, 3d_printer, sdr,
  weather_station, electronics_bench, camera, audio_recorder, other. Region must be coarse (`CA-ON`, `Ontario`); coordinates and street addresses are rejected.
- `POST /requests` {title, kind: observation|build|data_collection|field_recording, specs, data_format.fields (same mini-schema as Many Hands, applied to the
  returned metadata), deadline, region, required_equipment, required_skills, credit_type: acknowledgement|co_authorship|assists|paid, credit_group_id
  (needed for co_authorship), pay_amount_minor, safety_notes, declared_* flags, max_takers}.
  **Rule check**: any declared hazard/human-subject/protected-species flag, a keyword hit, or a `moderation.api.check_text` failure puts the request in
  `pending_review` (invisible to hobbyists) and files a `moderation.api.report`; moderators decide at `GET /review-queue` and `POST /review-queue/{id}` {accept, note}
  (`require_moderator`; the requester cannot self-approve). Keyword rules are a safety net, not a guarantee.
- `GET /requests` (open requests, best match for your profile first), `GET /requests/mine`, `GET /requests/{id}`, `GET /requests/{id}/matches` (requester; equipment must overlap,
  then skills + region + small tier bonus), `GET /requests/{id}/claims`, `GET /requests/{id}/submissions`.
- `POST /requests/{id}/claim` {note} (human, needs a profile, capped by `max_takers`); `POST /claims/{id}/decide` {accept} (requester; for `paid` requests this creates a
  **draft** escrow deal via `escrow.api.create_deal`, sandbox); `POST /claims/{id}/withdraw`; `GET /claims/mine`.
- `POST /claims/{id}/submissions` {metadata, notes, links (https)}: validated against `data_format`; keys like lat/lon/gps and coordinate-looking text are refused.
- `POST /submissions/{id}/decide` {accept, note} (requester). Accept: hobbyist's `accepted_count` +1, tier recalculated (newcomer 0, contributor 1+, regular 5+, trusted 15+),
  credit logged: `co_authorship` -> `ledger.api.log_contribution(credit_group_id, request_id, user, "data", ...)`, `assists` -> `assists.api.give` (pending the receiver's OK),
  `acknowledgement`/`paid` -> a record entry. Every accepted request appears in the hobbyist's record.

## api.py
`hobbyist_tier(db, user_id) -> str | None`, `export_user_data(db, user_id)`, `delete_user_data(db, user_id)`.

## Events
Publishes `proam.request_created|accepted`. Consumes `user.deleted` (profile, notes, credits deleted; requests closed; ids pseudonymised).

## Stubbed / known limits
`ledger.api.log_contribution` only accepts members of the group, so a hobbyist who is not in `credit_group_id` gets a record entry with a note instead of a ledger line
(the requester must add them to the group, or log by hand). No safety-notes templates, no image upload (links only), no dispute path beyond reject/resubmit.
