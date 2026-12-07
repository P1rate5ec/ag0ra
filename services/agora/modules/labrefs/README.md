# labrefs: Two-Way References

Before joining a lab, a candidate privately questions people who provably worked there. Both sides speak under
verified pen names (`profile.api.persona_for`). First version: private conversations only. **No public ratings,
no aggregate scores, ever** (the locked idea's optional "27 of 29" is deliberately not built).

**Feature flag `AGORA_FLAG_LABREFS` (default OFF).** Needs a lawyer's review (defamation, privacy) before launch;
listed in `docs/NEEDS_HUMAN.md`. When off, every route returns 404 `{"detail": "feature not enabled"}`.

## Flow
1. Anyone creates a lab: name, the PI's ORCID, institution domain (`POST /labs`). The PI's ORCID is never returned.
2. Members claim an affiliation (`former` | `current`) with one evidence type, verified on the spot; only the
   evidence TYPE is stored, never documents:
   - `coauthorship`: the PI's ORCID is in `integrations.api.coauthor_keys(user)`, or the user shares a DOI with an
     Agora account holding the PI's ORCID (`integrations.api.works_for`).
   - `email_domain`: the user's sign-in email domain equals (or is a subdomain of) the lab's institution domain.
   - `orcid_employment`: `OrcidEmploymentClient.employers(orcid)` lists the domain or lab name (fake returns nothing;
     swap with `service.set_orcid_client`).
   The PI can never claim. Every failure answers the same `400 could not verify this affiliation`.
   Former members are open to questions by default (can opt out); current members only if they opt in.
3. The candidate (needs an enabled pen name) opens an inquiry. Allowed only when at least `MIN_POOL = 3` eligible
   responders exist (eligible = open, not the PI, not the candidate, active human, no block either way).
   Rate limit: 3 inquiries/day (`moderation.api.allow_action`).
4. Every eligible member gets a private inbox invite + notification. Accept (needs a pen name) or decline;
   nobody is told about declines.
5. Each acceptance opens a 14-day thread: the alum first answers structured questions (mentoring, hours, authorship
   fairness, funding stability: 1-5; would join again: yes/no/unsure). Free text unlocks afterwards, is checked with
   `moderation.api.check_text`, and is rate-limited (30/hour). Either side can report (`moderation.api.report`,
   target `labrefs_thread:<id>`) and optionally close. Blocks close the thread.

## Routes (`/v1/labrefs`, all need auth; write routes need a human)
`GET /labs?q=` · `POST /labs` · `GET /labs/{id}/availability` -> `{inquiry_allowed}` (never a count) ·
`POST /labs/{id}/affiliations` · `GET /affiliations/me` · `PATCH /affiliations/{id}` ·
`POST /inquiries` · `GET /inquiries` · `GET /inquiries/{id}` · `POST /inquiries/{id}/close` ·
`GET /inbox` · `POST /invites/{id}/respond` · `GET /threads/{id}` · `POST /threads/{id}/answers` ·
`POST /threads/{id}/messages` · `POST /threads/{id}/report`

## api.py
- `flag_enabled() -> bool`
- `verified_labs_of(db, user_id) -> list[dict]` (own affiliations; never show to others)
- `export_user_data(db, user_id) -> dict` (affiliations, inquiries, invites, threads with only the user's OWN messages)
- `delete_user_data(db, user_id)`

## Events
Publishes `labrefs.inquiry_opened {inquiry_id}` (no user ids). Notifications via `agora.core.notify` to the recipient
only. Consumes `user.deleted` (deletes affiliations, inquiries, invites, threads and messages the user is part of).

## Threat model
Protected:
- **Counterparty**: sees a per-thread random participant id (`p_<hex>`), pen name, badges, and for the alum only
  "Verified member of this lab". Never user ids, persona ids, emails, real names, evidence type, invite ids, inquiry
  ids (alum side), how many people were asked, who declined or the acceptance order (threads sorted by random pid).
- **Other users / other alums**: cannot see inquiries, invites or threads; any id they try answers the same
  `404 {"detail":"not found"}` as a non-existent id (tested per route).
- **Small labs**: inquiries need k >= 3 eligible responders; availability is yes/no only.
- **Logs/events**: events carry only the inquiry id; message text is never logged.
- Tests in `services/tests/labrefs/` try to recover identity from every candidate and alum route.

NOT protected (tell users):
- **Content**: what someone writes ("I was there 2016-2019, did the cryo work") can identify them. The disclaimer asks
  people not to; moderation cannot catch it.
- **Pen names are stable** across Agora: the same pen name used elsewhere links activity together.
- **Small pools**: with exactly 3 eligible people a candidate who knows all three can still guess; k=3 is a floor.
- **Timing**: an alum who accepts right after a candidate mentioned the lab to them in person may be inferred.
- **Staff/DB access**: Agora operators can join tables (messages are not end-to-end encrypted).
- **Notifications** reveal to the alum that *someone* is asking about the lab.
- The PI may learn an inquiry exists if they themselves are told by a member.
