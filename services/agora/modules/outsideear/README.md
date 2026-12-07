# outsideear: Outside Ear

Confidential advice from a senior researcher with no detectable ties to your supervisor or institution, both sides
under verified pen names. **Personal peer advice, not legal, medical, HR or union counsel**: every request and
conversation response carries `framing` and a `crisis` text (crisis-line text is a placeholder until a human supplies
per-country resources; see `docs/NEEDS_HUMAN.md`). Not feature-flagged (the brief flags only labrefs and folklore).

## Flow
1. **Advisers volunteer** (`PUT /adviser`): topics and a monthly capacity (1-20). Must be senior
   (`profile.api.get_profile(...).career_stage` in faculty | industry | senior | emeritus | staff_scientist) and have
   an enabled pen name.
2. **Requester** (needs a pen name) describes the situation and topics and privately lists `named_parties`
   (people, emails, ORCIDs, institution domains) the adviser must have no ties to. The list is encrypted at rest and is
   **never returned by any route** (only in the requester's own data export). 3 requests/week.
3. **Matching**: active advisers with capacity left this month, ranked by `matching.api.search_people(topics)` plus topic
   overlap, excluding anyone tied to the requester or to a named party. Ties (`ties.py`): shared current group,
   connection (`requests.api.connections_of`), co-authorship (shared DOI or ORCID in `integrations.api` co-author keys),
   same institution email domain (public mail domains ignored; subdomains count). Named parties resolve by exact email,
   display name or ORCID to users (then tie-checked), and by domain. Blocks either way exclude. 3 advisers are offered
   at a time; a pass offers the next adviser; none left -> `no_match`.
4. **Adviser sees an anonymised offer**: topics + situation text only (no pen name, no ids, no named parties) and
   accepts or passes. First accept wins; other offers are withdrawn and then look exactly like a missing offer.
5. **Conversation**: in-module thread, **encrypted at rest** (Fernet, `crypto.py`), 30 days, then message bodies are
   purged (`api.purge_expired`, daily; also lazily on read). Per-conversation random participant ids; pen names and
   badges only. Report (`moderation.api.report`, target `outsideear_conversation:<id>`), close, block honoured.
   Choice documented: we picked the in-module encrypted thread over the Zulip DM bridge because a Zulip DM would
   expose both real Zulip accounts to each other and to Zulip admins.
6. **Thank-you** (requester only): stored encrypted and notified to the adviser under the pen name. With
   `count_on_profile=true` it also calls `assists.api.give(db, requester, adviser, text, context_kind="outside_ear")`,
   which **reveals the requester's identity to the adviser** (Assists are signed); that requires
   `reveal_identity_ack=true`.

## Routes (`/v1/outsideear`)
`GET /resources` · `PUT /adviser` · `GET /adviser/me` · `POST /requests` · `GET /requests` · `GET /requests/{id}` ·
`POST /requests/{id}/close` · `GET /offers` · `POST /offers/{id}/respond` `{accept}` · `GET /conversations/{id}` ·
`POST /conversations/{id}/messages` · `POST /conversations/{id}/close` · `POST /conversations/{id}/report` ·
`POST /conversations/{id}/thanks` `{text, count_on_profile, reveal_identity_ack}`

## api.py
- `is_tied(db, a, b) -> bool` (arm's-length check other features can reuse: arbiters, Settle It)
- `purge_expired(db) -> int` (daily job)
- `export_user_data(db, user_id) -> dict` (adviser settings, own requests incl. own named parties, own messages)
- `delete_user_data(db, user_id)`

## Events
No events of its own; notifications (`outsideear.offer|matched|message|thanks`) to the recipient only.
Consumes `user.deleted`.

## Threat model
Protected: no user ids, persona ids, emails, real names, request ids (adviser side) or named parties in any response to
the other side; the adviser sees nothing about the requester before accepting; offer counts and passes are never shown;
identical `404 {"detail":"not found"}` for anything not yours, missing, taken or withdrawn; text encrypted at rest;
bodies purged after expiry; tests try every route for leaks.

NOT protected:
- **The situation text** goes to up to 3+ advisers before one accepts; whatever identifying detail the requester writes
  there is seen by them. The UI must warn; nothing redacts it.
- **Undetectable ties**: friendships, past jobs, same department with a personal email, conference circles, and anyone
  without imported works. "No detectable ties" is all we can claim.
- **Encryption at rest** protects against a leaked database dump, not against Agora operators with the key. Without
  `AGORA_OUTSIDEEAR_KEY` the key is derived from an app secret (dev only).
- **Pen names are stable** across Agora.
- **Duty of care**: Agora cannot intervene in a crisis; the crisis text is a placeholder until a human provides it.
