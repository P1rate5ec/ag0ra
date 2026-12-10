# search

One search box for members: people, groups, posts, papers and the member's own chats. No tables of its own.

## Route (`/v1/search`)
`GET /search?q=&type=all|people|groups|posts|papers|messages&limit=1..50` (MemberHuman: humans who passed the age check;
AI agents get 403). Rate limited to 60 searches a minute per member (moderation's `allow_action` when present, else in-process); 429 above.
Response: `{query, type, results: [{type, id, title, snippet, url, score, ...}], counts: {type: n}, unavailable: {type: reason}}`.
Queries shorter than 2 characters return nothing. With `type=all` each type gives at most 5 results, merged by score.
`url` is a web route (`/profile/{id}`, `/chats/{group_id}`, `/chats`, `/home?status={id}`), except papers (`https://doi.org/...`
or the source's URL). Snippets are plain text; clients escape them. Extras: groups `member`, `state`, papers `year`, `doi`, `mine`.

## Privacy rules
- **People**: active humans whose account name or visible profile matches (`profile.api.visible_profile` for the viewer:
  a field the owner hid never produces a hit, it is only a read-only prefilter), plus `matching.api.search_people`
  meaning-based hits (the snippet still comes from the visible profile, never from the matcher's `why`). Blocks hide
  both ways (`moderation.api.blocked_ids`). An email-shaped query is an exact address lookup, only for members whose
  `account.api.privacy_prefs(...)["discoverable_by_email"]` is true (missing = false); it is never text-matched.
  Teen protection: `moderation.api.can_discover` / `can_contact` / `can_request` when present (first found wins,
  `(bool, reason)` tuples accepted); otherwise an adult only finds a 13 to 17 member when they share a group.
- **Groups**: groups the viewer is in, plus groups listed publicly (`groups.api.is_listed`: `meta.visibility == "public"`, or a
  legacy `discoverable`/`listed` flag without an explicit visibility; open; not an interview room or post discussion; creator not in a
  block with the viewer). Never a private group for a non-member. Each hit has `state` (the viewer's membership state); banned
  viewers get no hit; a non-member's `url` is `/join/{id}` (preview + ask to join), a member's `/chats/{id}`.
- **Posts**: the social bridge's `search_statuses` (as the viewer when their feed token is known) merged with Agora's
  own feed index (`feed_posts`, every word of the query in any order, at most 8 words), de-duplicated; only statuses with an explicit `public` visibility or the viewer's own (fail
  closed); blocked or inactive authors dropped; a 13 to 17 author's posts are dropped for viewers the teen rule
  (`moderation.api.teen_pair_allowed`) does not allow, so posts are not a side door to people search's teen protection.
- Groups, posts, papers and messages read blocks strictly: if blocks cannot be read the type is listed in `unavailable`.
- **Papers**: works imported by members (`integrations_works`), by title or abstract, de-duplicated by DOI/title; owners
  must be active and not in a block with the viewer. Results never say which member holds a paper (`mine` only tells the viewer about themselves).
- **Messages**: the chat bridge's `search_messages(viewer's chat user id, q, limit)` only; never anyone else's. Without that
  method (or a chat account) the type is listed in `unavailable`. The real chat client needs the member's own key and returns nothing otherwise.
- Logs: counts and type only, never the query or the searcher.

Cross-module reads that have no `api.py` function yet (read-only, lazy, tolerant of the module missing): `profile.models.Profile`
(candidate prefilter), `feed.models.FeedPost`, `integrations.models.IntegrationWork`. Better as `search_*` functions in those
modules' `api.py`; swap when they exist.

## api.py
`search(db, viewer_id, q, kind="all", limit=20) -> dict` (same rules as the route, no rate limit).

## Events
Publishes nothing, consumes nothing.
