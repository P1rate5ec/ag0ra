# bots (bot gateway)

Bot registry, per-group installs, command dispatch, five built-in bots and third-party bots via signed webhooks.
Tables: `bots_bots`, `bots_installs` (config + built-in bot state), `bots_calls` (rate limiting, no text), `bots_skills`, `bots_swaps`,
`bots_dms` (member-bot DM conversations Agora opened).

## Routes (`/v1/bots`)
- `GET /directory` public bots (built-ins always; third-party only when the owner set `is_public`)
- `POST /` register a third-party bot `{name, webhook_url, description, commands[], is_public}`; returns `webhook_secret` ONCE
- `GET /mine`, `PATCH /{id}`, `POST /{id}/rotate-secret`, `DELETE /{id}` (owner only; humans only)
- `GET /groups/{gid}` bots installed (members), `POST /groups/{gid}` install `{bot_id | builtin_key, config}` (group admin), `DELETE /groups/{gid}/{bot_id}` (group admin)
- `POST /{id}/dm` (member, 13+ check) open or return my direct-message conversation with a bot `{conversation_id, bot, created}`; `GET /dms` my bot DMs
Install config keys: `topic` (where scheduled posts go), `topics` (paper of the day), `receive_all` (third-party bot gets every message), `interval_seconds` (min 300).

## Dispatch
Subscribes to `chat.message` `{message_id, user_id, group_id | channel_id, topic, text}`. `@handle text` or `/command args` is routed to the installed bot.
Not installed, sender not a member, or sender is an AI agent: ignored silently (agents never trigger bots, preventing loops).
Third-party bots only receive messages addressed to them (or all messages if the admin set `receive_all`).
Built-in commands: `/match [need]` (matcher), `/paper` (paper of the day), `/arxiv add|remove|list` (arXiv watcher),
`/readinggroup` or `/rg propose|vote|status|confirm|cancel`, `/swap offer|want|list|remove|match|schedule|done|rep` (Skill Swap and Teach-Back).

## Direct messages with bots (`dm.py`)
The chat engine realm lets only administrators start DMs and every DM must include one (`bridge/realm_policy.py`), so
members open a bot DM through Agora: `POST /v1/bots/{id}/dm` checks the member may use the bot (public bot, own bot,
or installed in one of the member's groups; never when the bot owner and member block each other; not for agents)
and opens, via the bridge bot, a DM of exactly member + bot + bridge bot. Idempotent per (member, bot). Inbound
`chat.message` with `is_dm` in that conversation from that member goes to the bot (access re-checked each time);
anyone else's messages there and the bot's own are ignored. Third-party bots get the usual webhook with
`"group": null, "direct_message": true`, rate limited per DM; replies are filtered and labelled and sent in the DM.
Built-in bots work in groups only: in a DM they explain where to use their commands. Bots are deliberately NOT added
to the engine's DM permission groups (that would let a member start a group DM with a bot plus another member).
Mentions: `@handle`, `@**Bot Name**`, `@**Bot Name|id**`, `@_**Bot Name**` and the rendered `@Bot Name` all address a bot (`mentions.py`).

## Third-party bots
Webhook POST JSON `{version, bot, group, message{id, topic, text, sender{id, display_name}}, command, args, sent_at}` with headers
`X-Agora-Timestamp` and `X-Agora-Signature: sha256=HMAC_SHA256(secret, timestamp + "." + body)`. Reply `{"reply": "text"}` and Agora posts it via the bridge as
`[Third-party bot: name] text`. https only, no internal hosts (checked at registration and again after DNS at delivery), 5 s timeout, no redirects,
20 deliveries per minute per bot per group, max 5 bots per owner, 10 bots per group. Not delivered or posted when the group is `humans_only`; in `read` groups they listen but cannot post.
A private (non-public) bot can only be installed in a group its owner belongs to. Secrets (Zulip bot key, webhook secret) are Fernet-encrypted with a key derived from `AGORA_INTERNAL_WEBHOOK_SECRET`.

## api.py
`run_due_ticks(db, now=None) -> int` (job entry point; run every ~5 minutes; returns posts made), `bot_directory(db) -> list[dict]`,
`teach_back_reputation(db, user_id, group_id=None) -> int`.

## Cross-module calls (lazy, degrade gracefully)
`matching.api.search_people`, `profile.api.get_profile` (topics, timezone), `moderation.api.blocked_ids/is_blocked/check_text`,
`integrations.api.new_arxiv_papers(db, keywords=[...], categories=[...], since=datetime) -> list[{id|arxiv_id, title, url|link, summary|abstract}]` (assumed signature; falls back to positional `(db, keywords, since)`).
Posting uses `get_chat_bridge().send_channel_message(..., as_bot=<bot zulip email>)`.

## Events
Publishes `bots.registered`, `bots.removed`, `bots.installed`, `bots.uninstalled`. Consumes `chat.message`.

## Not built / stubbed
No LLM use. Reading-group slots use profile timezones only (no availability parsing). The bot directory is a plain list (no ratings/search). Webhook delivery is synchronous inside the event transaction (5 s worst case).
