# feed

Agora's layer on top of Mastodon (clients call Mastodon directly for posting and the plain timeline). Everything goes through `get_social_bridge()`.

## Routes (`/v1/feed`)
- `GET /home` chronological Mastodon home timeline, enriched (`author` = Agora user id + display profile, `discuss_group_id`, set only when the viewer is a member), blocked and muted users and posts with the viewer's muted words (`moderation.api.muted_words`) removed for that viewer only. Members without a linked feed get `{items: [], feed_linked: false}` (not an error); otherwise `feed_linked: true`. Same for `/for-you`.
- `GET /for-you` (and `POST /for-you` `{limit, seen: [status ids]}`): the For you list. Which ranker answers is the
  server setting `AGORA_FEED_FOR_YOU`:
  - `classic` (default): the launch ranker in `ranking.py` (similarity to the research fingerprint, recency,
    engagement, in-network; safety filters; author diversity).
  - `personal`: the pipeline in `foryou/` (design, privacy rules and what X's published code contributed:
    `docs/feed/for-you-design.md`). Candidates from the member's timeline, the public-post index (nearest to their
    research profile; posts by connections and group-mates) and the public timeline; admission rules (`pipeline._admit`:
    audience, blocks both ways, mutes, muted words, banned/unknown authors, the younger-member rules, authors who
    opted out, age); score = sum(weight x signal) with signals `answers`, `asks`, `match`, `topic`, `taste`, `follow`,
    `tie`, `field`, `fresh`, `discussion` (`params.py` holds every number); multipliers (out of network, seen, show
    less, author repeat, same topic); every post not read with the member's own engine token is re-read with it
    before it is shown. Each item carries `why` `{lead, source, reasons: [{code, share, fields?, tie?}],
    adjustments: [{code, factor}]}`; the answer also carries `ranker`, `personalized`, `cold_start`. The `seen` list
    comes from the browser tab, only lowers rank, and is neither stored nor logged (hence the POST body).
- `GET /for-you/about` every signal with its weight, every adjustment, and what is never used.
- `GET|PUT /preferences` `{home_default: following|for_you, personalize, learn_from_activity, recommendable}` plus
  read-only `recommendable_locked` (younger members are never suggested), `ranker`, `signals` (row counts by kind).
  Switching `learn_from_activity` off deletes the liked/saved rows. Humans only to change.
- `POST|DELETE /posts/{id}/feedback` `{kind: less|more}` "Show less / more like this": private, the author is never
  told, nothing is written to the feed engine. `less` also hides that post. 300/hour. `DELETE /signals` forgets all.
- `GET /suggestions` `{people, groups}` (people via `matching.api.search_people(..., viewer_id=)`, muted people and younger-member/adult pairs without a shared group left out; open "discuss" groups the viewer is not in, each with the `status_id` to join through `POST /posts/{status_id}/discuss`).
- `POST|DELETE /follow/{user_id}` follow / unfollow via Mastodon; publishes `feed.followed {follower_id, followee_id}`. Humans only.
- `POST /posts/{status_id}/discuss` create or return the post's discuss group (`kind="discuss"`), posts the link into it; a non-member who calls it joins.
- `POST /groups/{group_id}/share-summary` `{text, visibility}` member only; posts to the feed as the user; publishes `feed.summary_shared`.
- Home interactions (`interactions.py`, all with the member's own engine token, so the feed engine enforces who may
  see what; Agora's own rules fail closed: a block either way is a 404, the teen-pair rule stops replies, a moderation
  error is a 500, never an allow):
  - `POST /posts` `{text (0-500), visibility: public|unlisted|private|direct, media_ids (<=4), spoiler_text (<=200),
    sensitive}`: text may be empty only with photos. 60 posts/hour. Returns `{status_id, visibility, in_reply_to,
    status}`; `status` is the new post as its author sees it (null if reading it back failed). The engine adds posts
    to timelines in a background job, so the app shows `status` at once instead of waiting for `/home` to catch up.
  - `POST /posts/{id}/replies` same body; `visibility` defaults to the parent's and is clamped so a reply never reaches
    further than the post it answers. 60 replies/hour. Publishes `feed.status` and `feed.replied`.
  - `GET /posts/{id}` `{status, ancestors, descendants}` (the conversation), blocked/muted authors removed.
  - `DELETE /posts/{id}` own posts only (403 otherwise); removes the index row; publishes `feed.deleted`.
  - `POST|DELETE /posts/{id}/like`, `/repost` (body `{visibility}`; only public/unlisted posts), `/bookmark`: return
    `{status_id, favourited, reblogged, bookmarked, favourites, reblogs, replies}`. 600 likes+reposts/hour.
  - `GET /bookmarks` the member's saved posts (private: the author is not told).
  - `POST /media` multipart `file` + `alt` (required): JPEG/PNG/WebP/GIF <= 8 MB, <= 40 MP. `media.py` rebuilds the
    image from its pixels (no EXIF/GPS/XMP/ICC/comments/PNG text), keeps it upright, and sends it as `photo.<ext>`
    (the member's file name never leaves Agora). 60/hour.
  - `/home` and `/for-you` items carry the viewer's own `favourited/reblogged/bookmarked` (filled through
    `statuses_as` when the list was read without their token), `mine`, `visibility`, `spoiler_text`, `media`
    (`{id, type, url, preview_url, description}`), `in_reply_to_id`, and for reposts `boosted_by` + `timeline_id`.
  - Bridge methods used (optional, via getattr): `status_as`, `statuses_as`, `context`, `favourite`, `reblog`,
    `bookmark`, `bookmarks`, `upload_media`, `post_rich`. Verified against a real feed engine:
    `tests/live/test_feed_interactions_live.py`; browser walk: `web/e2e/home-social.live.mjs`.
- Dead Ends board: `POST /dead-ends`, `GET /dead-ends?q=&method=`, `GET|PATCH|DELETE /dead-ends/{id}`. Visibility `private` (author + connections via `requests.api.connections_of`) or `public`; search is by text embedding and method tag; blocked authors hidden.

## api.py
`index_status(db, status) -> FeedPost | None` (only public and quiet-public text gets an embedding), `rank_for_you(db, user_id, limit=40, weights=None) -> list[dict]` (the classic ranker), `export_user_data(db, user_id) -> dict` (includes `for_you`: preferences and feedback rows), `delete_user_data(db, user_id)`.

## Events
Consumes `feed.status {status_id, account_id, text, created_at, visibility}` (indexes with an embedding) and `user.deleted {user_id}` (erases posts and dead ends). Publishes `feed.followed`, `feed.summary_shared`, `feed.posted`, `feed.replied`, `feed.deleted`.

## Tables
`feed_posts`, `feed_discussions`, `feed_dead_ends`, `feed_preferences`, `feed_signals` (a member's private For you feedback: capped at 300 rows, ignored after 180 days).

## Stubbed / not done
The `personal` For you ranker is tested only against the stand-in engine and the stand-in embedding model; its weights are reasoned defaults, not measured. Community Notes are not built. Post editing and scheduled posts are not offered (the audit plan allows edit only with defined audit semantics). Likes and reposts notify the author through the bridge poller (no post text in them); replies arrive as mentions. Nothing publishes `feed.status` yet (needs the bridge's Mastodon webhook/stream); until then For You embeds candidate text on the fly. Engagement counts come from the live bridge status, not stored.

## Mentions of younger members (review safety #1)
`create_post` and `share_summary` pass the text through `mentions.guard_mentions`: a mention of a member the author may not reach (teen rule or a block) has its "@" replaced by the full-width "＠", so the feed engine does not notify or link it. Nothing tells the author which. Lookup failure: every mention is defused (fail closed). No younger member on the feed: no lookup.
