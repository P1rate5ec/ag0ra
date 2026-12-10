# For you: design (2026-12-09)

Status: built behind `AGORA_FEED_FOR_YOU=personal` (default `classic` = the launch ranker). Tested only against the
stand-in feed engine and the stand-in (word-overlap) embedding model. Nothing here has run against the real feed
engine or a real embedding model yet.

## What X publishes, and what we may reuse

| Repository | Licence | What it is | Use for Agora |
|---|---|---|---|
| `xai-org/x-algorithm` (read at commit `b69f594`, 2026-12-09) | Apache-2.0 | The current For You system: Home Mixer (pipeline), Thunder (posts from accounts you follow), Phoenix (a Grok-based transformer that retrieves and ranks), value model (weighted sum), visibility filtering. | The design, and code if we ever want it, with the licence text and a notice of changes. No trained model weights are a usable drop-in for us. |
| `twitter/the-algorithm` and `the-algorithm-ml` (2023) | AGPL-3.0 | The older system (SimClusters, TwHIN, heavy ranker). | Ideas only. Copying code would put Agora's services under AGPL, so no code is taken. |

Ideas, formulas and architecture are not copyrightable, so the pipeline shape can be followed freely. This build
copies no X code. One formula (the author-diversity multiplier) follows `xai-value-model/scoring.rs`.

What does not transfer: Phoenix learns from billions of logged impressions, dwell times and clicks. Agora has no such
log, should not build one (privacy first), and is far too small to train on. So Agora keeps X's *shape* and replaces
the learned model with a small set of signals a member can read.

## X's pipeline mapped onto Agora

| X stage | X | Agora |
|---|---|---|
| Query hydration | engagement history, follows | the member's own research fingerprint, follows, connections, group-mates, blocks, mutes, feed preferences, explicit feedback |
| Candidate sources | Thunder (in-network), Phoenix retrieval, SimClusters, popular posts | `following` (the member's own timeline, read with their own token), `similar` (vector search over the public-post index), `circle` (public posts by connections and group-mates), `recent` (the public timeline) |
| Pre-scoring filters | duplicates, age, own posts, out-of-network replies/reposts, blocked/muted, muted keywords, seen | the same, plus Agora's rules: banned/deleted authors, unknown authors, the younger-member rules, authors who opted out, non-public posts never leave their audience |
| Scoring | Phoenix predicts P(like), P(reply), ...; score = sum of weight x probability | score = sum of weight x signal, ten readable signals (below) |
| Adjustments | author diversity, out-of-network discount | the same two, plus "you already saw this", "you asked for less like this", near-duplicate topics |
| Selection | top K | greedy top K under the diversity multipliers, one post per conversation |
| Post-selection filters | visibility filtering | every post not read with the member's own token is re-read with it; what the engine will not show them is dropped |

## Signals (all in `foryou/params.py`, shown to members in "How For you works")

| Signal | Meaning | Data used |
|---|---|---|
| answers | the post is close to one of the open questions on the member's own profile | the member's own open questions; public post text |
| asks | the post asks a question and is close to the member's research profile | as topic, plus a question mark outside links |
| match | the author is a strong research match for the member | the matching module's fingerprints (never built from private fields); authors hidden from matching score 0 |
| topic | the post is close to the member's research fingerprint | the member's own profile vector; the post's text (public or quiet-public posts only) |
| taste | close to posts the member asked to see more of, or (only if they opt in) liked or saved | the member's own feedback rows |
| follow / tie | they follow the author; they are connected; they share a group | the member's own relationships |
| field | the author lists a field the member also lists | only author fields this viewer may see |
| fresh | recency, half-life 24 h | post time |
| discussion | replies, reposts and likes, log-scaled and capped, low weight | public counters |

Never used: dwell time, clicks, impressions, direct messages, group chat, followers-only post text, private profile
fields of other people, other people's likes or saves, anything from outside Agora.

The first three are Agora's own: the feed exists to help the right researchers find each other, so a post that speaks
to your open question, a question you could answer, and a post by someone you match with all outrank plain topical
overlap. "Missing piece" needs can become a fourth once that feature is switched on (its api is `off` at launch).

## Privacy rules the ranker keeps

1. A post never leaves its audience. Out-of-network candidates must be `public`; followers-only posts appear only for
   people the engine already delivers them to, and their text is never embedded. Direct posts never appear.
2. Blocks (both directions), mutes, muted words, bans and the younger-member rules are applied before scoring and
   again on the final list. If a safety lookup fails, the request fails (503) or the post is dropped: never shown.
3. Younger members' posts are never recommended to people who do not follow them, and a younger member is only shown
   an adult's post (or the reverse) when `moderation.api.may_reach` allows that pair.
4. Authors can opt out of being recommended to non-followers (`recommendable`).
5. "Seen" state stays in the browser tab and is sent in a request body, never stored and never in a URL.
6. Feedback ("show less", "show more") and opt-in activity signals are private to the member, exportable, deleted
   with the account, capped at 300 rows and ignored after 180 days. One button deletes them all.
7. The explanation uses only the viewer's own data and facts they can already see. It never names a group and never
   says who else liked a post.
8. No per-request logging of what was shown.

## Member controls

- Home opens on Following (chronological) unless the member chooses For you. Following is always one tap away.
- "Why this post?" on every For you card: source, top reasons, adjustments.
- "Show less like this" / "Show more like this" on every For you card.
- Settings: default tab; use my research profile; learn from my likes and saves (off by default); let For you suggest
  my public posts; reset what For you has learned.

## Left out on purpose

A trained model, impression logs, cross-field exploration slots, a new-author boost, trending, ads blending. The first
two conflict with the privacy position; the rest can be added as sources or multipliers without changing the pipeline.

## Before it can be called working

- Run against the real feed engine (paging, the batched status read, the status webhook that fills the index).
- Wire a real embedding model; with the stand-in, "topic" only matches shared words.
- Tune weights with real members; today's numbers are reasoned defaults, not measurements.
