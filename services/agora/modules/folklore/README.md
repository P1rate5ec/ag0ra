# folklore: The Folklore File

What insiders of a field, method, instrument, process, venue, funder or organisation all know and nobody writes
down. A statement becomes visible to signed-in members only when enough **independent verified insiders** confirm it.

**Feature flag `AGORA_FLAG_FOLKLORE` (default OFF).** Needs a lawyer's review (defamation, pile-ons) before launch;
listed in `docs/NEEDS_HUMAN.md`. When off, every route returns 404 `{"detail": "feature not enabled"}`.

## Rules
- **Insider** of a scope = every token of the scope name appears in the user's *verified* evidence: imported works
  (`integrations.api.works_for`: titles, topic names/fields) or shown persona badges (`profile.api.persona_for`).
  Self-declared profile fields do not count.
- **Submit** (`scope_kind` in field|method|instrument|process|venue|funder|organisation): only insiders; 5/day;
  `moderation.api.check_text`; statements about **named individuals are rejected** by a heuristic (honorifics, @handles,
  "X's lab", two capitalised words that are not organisation words) — false positives ask the user to rephrase.
- **Review**: up to 40 other insiders are asked privately, excluding anyone tied to the submitter (shared current group
  via `GroupMember`, co-authorship via shared DOI or ORCID in `coauthor_keys`). Candidates come from
  `matching.api.search_people` plus a scan of active humans. Reviewers vote confirm / dispute / abstain, blind to counts
  and to the submitter.
- **Visible** when independent confirmations >= K (`AGORA_FOLKLORE_K`, default 5, minimum 3) and
  disputes / (confirms + disputes) < 0.34. Confirmers who are tied to each other (group or co-authorship) form one cluster
  and count once.
- **Batch only**: status changes happen in `run_maintenance` (schedule daily; also `POST /admin/maintenance`), never on a
  vote, so the moment an entry flips cannot be tied to one person's vote.
- **Decay**: votes older than 365 days stop counting. A visible entry that falls below the bar becomes `stale` (hidden),
  and its confirmers are asked to re-confirm; their review shows `reconfirm: true`.
- **Shown**: text, scope, a confirmation band (`5-9`, `10-24`, `25+`) and last-confirmed month. Never who.
- **Report/takedown**: any member can report a visible entry (`moderation.api.report`, target `folklore_statement:<id>`);
  3 distinct reports hide it until a moderator chooses `takedown` or `restore`. Submitters can withdraw.

## Routes (`/v1/folklore`)
`POST /statements` · `GET /statements/mine` · `POST /statements/{id}/withdraw` · `GET /reviews` ·
`POST /reviews/{id}` `{vote}` · `GET /entries?scope_kind=&scope_name=` · `POST /entries/{id}/report` ·
moderators: `POST /admin/statements/{id}` `{action: takedown|restore}` · `POST /admin/maintenance`

## api.py
- `flag_enabled() -> bool`
- `visible_entries(db, scope_kind="", scope_name="") -> list[dict]`
- `run_maintenance(db) -> {"checked", "changed"}` (daily job)
- `export_user_data(db, user_id) -> dict` (own statements, votes, reports)
- `delete_user_data(db, user_id)`

## Events
Publishes none of its own; notifications via `agora.core.notify` (`folklore.review`, `folklore.reconfirm`).
Consumes `user.deleted` (deletes own statements with their reviews, own votes and reports).

## Threat model
Protected: submitter and reviewer identities are never in any response (entries, reviews, own statements); reviewers
cannot see counts; any id a caller may not act on answers the same `404 {"detail":"not found"}` as a missing id;
batch status changes blunt vote-timing inference; ties-based clustering blunts one lab stuffing confirmations.

NOT protected:
- Text can still identify or harm someone despite the name heuristic (descriptions, nicknames, lowercase names).
  The heuristic is a tripwire, not a guarantee: moderation and legal review are required.
- In a tiny scope, a submitter who knows the few insiders can guess who confirmed.
- Ties are only what Agora can detect (groups, imported co-authorship). Friends, same-department colleagues and
  sock-puppet accounts with imported works are not detected.
- A consensus can be wrong; the band shows agreement, not truth. Decay mitigates freezing.
- Agora operators can see who submitted and voted in the database.
- Reviewer selection scans users in Python (fine for launch scale; needs an index-backed insider table later).
