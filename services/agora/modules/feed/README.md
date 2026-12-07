# feed

Agora's layer on top of Mastodon (clients call Mastodon directly for posting and the plain timeline). Everything goes through `get_social_bridge()`.

## Routes (`/v1/feed`)
- `GET /home` chronological Mastodon home timeline, enriched (`author` = Agora user id + display profile, `discuss_group_id`, set only when the viewer is a member), blocked and muted users and posts with the viewer's muted words (`moderation.api.muted_words`) removed for that viewer only. Members without a linked feed get `{items: [], feed_linked: false}` (not an error); otherwise `feed_linked: true`. Same for `/for-you`.
- `GET /for-you` launch ranker: in-network + public candidates, score = sum(weight * signal) (similarity to the viewer's research fingerprint, recency, engagement, in-network), then safety filters (blocked, non-public out-of-network, own posts) and author diversity. No fingerprint -> recency. Pure scoring in `ranking.py`, weights in `ranking.Weights`.
- `GET /suggestions` `{people, groups}` (people via `matching.api.search_people(..., viewer_id=)`, muted people and younger-member/adult pairs without a shared group left out; open "discuss" groups the viewer is not in, each with the `status_id` to join through `POST /posts/{status_id}/discuss`).
- `POST|DELETE /follow/{user_id}` follow / unfollow via Mastodon; publishes `feed.followed {follower_id, followee_id}`. Humans only.
- `POST /posts/{status_id}/discuss` create or return the post's discuss group (`kind="discuss"`), posts the link into it; a non-member who calls it joins.
- `POST /groups/{group_id}/share-summary` `{text, visibility}` member only; posts to the feed as the user; publishes `feed.summary_shared`.
- Dead Ends board: `POST /dead-ends`, `GET /dead-ends?q=&method=`, `GET|PATCH|DELETE /dead-ends/{id}`. Visibility `private` (author + connections via `requests.api.connections_of`) or `public`; search is by text embedding and method tag; blocked authors hidden.

## api.py
`index_status(db, status) -> FeedPost | None`, `rank_for_you(db, user_id, limit=40, weights=None) -> list[dict]`, `export_user_data(db, user_id) -> dict`, `delete_user_data(db, user_id)`.

## Events
Consumes `feed.status {status_id, account_id, text, created_at, visibility}` (indexes with an embedding) and `user.deleted {user_id}` (erases posts and dead ends). Publishes `feed.followed`, `feed.summary_shared`.

## Tables
`feed_posts`, `feed_discussions`, `feed_dead_ends`.

## Stubbed / not done
Community Notes are not built. Nothing publishes `feed.status` yet (needs the bridge's Mastodon webhook/stream); until then For You embeds candidate text on the fly. Engagement counts come from the live bridge status, not stored.
