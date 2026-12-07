# ideamarket (Idea Market)

Good, novel, specific ideas are matched to builders. The originator gets, by default, a credit plus 5% of net
revenue for 5 years (optional cap). Flow: seal -> teaser -> prior art + expert scores -> match (optional Forgetful
Referee overlap check) -> both humans sign the Idea Agreement -> reveal -> Deal Card (escrow).

**Legal caveats (also returned as `notice` in responses).** Ideas alone are generally not legally protectable. The
seal proves what was written and when; it is not a patent. The Idea Agreement (`terms.py`) is a template that no
lawyer has reviewed; revenue-share enforceability and the securities position are open (docs/NEEDS_HUMAN.md).
Nothing here is legal advice. **No equity in v1**: terms that mention equity, shares, stock, options, warrants,
convertibles or securities are rejected with 400. Agora never holds funds.

**Flag.** `AGORA_FLAG_IDEAMARKET=1` turns on the matching/payment half (`/interest`, `/matches/*`); default OFF
(those routes answer 404 "feature not enabled"). Ideas, teasers, prior art and scores are always on. List and
detail responses carry `matching_enabled`.

**Invariant.** `full_text` is stored encrypted (`agora.core.crypto`) and leaves the module only through
`service.read_full_text`: the owner, or a builder whose match is `signed` (both `require_human` signatures).
Teaser cards, match objects, events, notifications, the escrow Deal Card and the prior-art client never carry it.
AI agents never receive a revealed idea. Each builder read is logged (`ideamarket_reveals`, event `ideamarket.idea_revealed`).

## Routes (`/v1/ideamarket`)
| Route | Who | Notes |
|---|---|---|
| `POST /ideas` `{title, teaser, full_text, fields[], terms?}` | human | -> idea `{id, status:"sealed", seal_id, sha256, teaser, terms, full_text, ...}`. `terms`: `{revenue_share_pct=5 (0..25), years=5 (1..20), cap_minor?, credit=true, note?}`. Title+teaser pass `moderation.check_text`. |
| `GET /ideas?field=&mine=` | any | `{items:[card], notice, matching_enabled}`; card = `{id, title, teaser, fields, scores, prior_art, status, terms, owner_id, seal_id, sha256, created_at}`; never `full_text`. Blocked owners hidden. |
| `GET /ideas/{id}` | any | card + `full_text` (null unless allowed) + `full_text_visible`. |
| `POST /ideas/{id}/withdraw` | owner | status `withdrawn` (hidden from others). |
| `POST /ideas/{id}/prior-art` | owner | -> `{id, novelty 0..1, similar:[{title, source, score}], basis, checked_at}`. |
| `POST /ideas/{id}/scores` `{novelty, specificity, feasibility (1-5), note?}` | human expert | not the owner; must share a field (`matching.api.fields_of`, case-insensitive); one score per expert (re-post replaces) -> `{id, scores:{count, novelty, specificity, feasibility, overall}}`. |
| `POST /ideas/{id}/interest` `{pitch, existing_work?}` | human builder, flag | -> match `{id, status:"proposed", overlap_check, ...}`. 409 on a second open match, 404 when blocked. |
| `GET /matches?mine=1`, `GET /matches/{mid}` | party, flag | only the caller's matches; strangers get 404. |
| `POST /matches/{mid}/accept`, `/decline` | owner (human), flag | proposed -> accepted / declined. |
| `POST /matches/{mid}/sign` | each party (human), flag | needs `accepted`; both signatures -> `signed`, idea `matched`. |
| `POST /matches/{mid}/deal` `{amount_minor, currency="USD"}` | party (human), flag | needs `signed`; creates a draft escrow deal (builder = buyer, originator = seller, one `both_sign_off` milestone, agreement text as licence terms) -> match + `deal_id` (null when escrow is missing). Idempotent. 422 without `amount_minor`. |

Match object: `{id, status, idea_id, idea (card), owner_id, builder_id, role, pitch, terms, agreement, agreement_sha256,
overlap_check ("done"|"skipped"|"failed"), overlap (answers), owner_signed, builder_signed, can_read_full_text, deal_id, created_at, notice}`.

## api.py
- `is_enabled() -> bool`
- `teaser_card(db, idea_id) -> dict | None`
- `scores(db, idea_id) -> dict`
- `has_signed_agreement(db, idea_id, builder_id) -> bool`
- `full_text_for(db, idea_id, viewer_id) -> str | None` (same rule as the route; logs the reveal)
- `export_user_data(db, user_id) -> dict`, `delete_user_data(db, user_id) -> None`

## Events
Published: `ideamarket.idea_sealed {idea_id, owner_id, seal_id}`, `ideamarket.interest {match_id, idea_id, builder_id}`,
`ideamarket.agreement_signed {match_id, idea_id, owner_id, builder_id, agreement_sha256}`,
`ideamarket.idea_revealed {idea_id, match_id, viewer_id}`, `ideamarket.deal_created {match_id, deal_id}`; `notify` to the parties.
Consumed: `user.deleted` (ideas blanked and withdrawn, scores dropped, open matches declined).

## Other modules used (lazy, all optional)
`seal.api.seal_hash` (hash only; falls back to `seal_id = "local-sha256:<prefix>"`), `moderation.api`
(`check_text`, `is_blocked`, `blocked_ids`), `matching.api.fields_of`, `referee.api.run_check` (only when the builder
supplies `existing_work`; answers only are stored), `escrow.api.create_deal`.

## Stubbed / unverified
- Prior art: `priorart.LocalPriorArtClient` compares the public title + teaser with other Agora teasers using the
  local embedder. No external source (OpenAlex, patents) is wired; `priorart.set_client` takes a real client. It is a
  similarity hint, not a prior-art search.
- Referee overlap check: tested with a fake referee only, never against the real `referee` module or a real runner.
- Deal Card: `create_deal` is tested against the real escrow module up to the draft deal; propose/sign/fund/release
  happen in escrow's own routes and are not exercised here. The revenue share itself is not computed, tracked or
  enforced by any code: it exists only as text in the agreement.
- Signing is a timestamp per human on a hashed template, not a qualified e-signature.
- `ipregistry` is not called (no licence record is written).
- No Postgres run, no migration; tests are SQLite only.

## Overlap check timing (decided by the founder, 2026-12-05)
The Forgetful Referee overlap check runs **only after both sides have signed** the Idea Agreement, through
`POST /matches/{mid}/overlap {existing_work}` (builder, human, once per match; 409 before signing). `existing_work` sent to
`/interest` is accepted but ignored, so a builder cannot probe a sealed idea by guessing before signing. Any wording above
that places the check at `/interest` is superseded by this section.
