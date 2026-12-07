# moderation

One safety layer for chat, feed and Agora's own features: block, report, one moderator queue, content filter,
suspend/ban, appeals, rate limiting. Satisfies App Store guideline 1.2 (filter, report, block, contact info, minimum age 13 in the policy).

## Routes (`/v1/moderation`)
- `GET /policy` (public): rules summary, `contact_email` (placeholder), `minimum_age: 18`.
- `POST /blocks/{user_id}`, `DELETE /blocks/{user_id}`, `GET /blocks`. Block mutes on Zulip (`set_muted`), blocks on Mastodon (`SocialBridge.block`), publishes `moderation.blocked`.
- `POST /reports` `{kind, target_id, reason, details, evidence_ids, target_user_id?}`. kinds: user, chat_message, feed_status, profile, group, agent, other. reasons: spam, harassment, hate, sexual, violence, self_harm, impersonation, scam, minor, other. 20/hour per user. For non-user kinds pass `target_user_id` so a moderator can act on the owner.
- Moderators: `GET /queue?status=open|assigned|resolved|pending`, `POST /queue/{id}/assign`, `POST /queue/{id}/resolve {action: dismiss|warn|remove_content|suspend|ban, note}`, `GET /audit`, `POST /users/{id}/unban`, `GET /appeals`, `POST /appeals/{id}/decide {overturn, note}`.
- Users: `GET /me/actions` (adds `reason_category` from the linked report, `content` {kind, target_id} | null, `appeal` {id, status, decision_note} | null), `POST /actions/{action_id}/appeal` (one per action).
- Personal safety (`safety.py`, `safety_routes.py`; writes need `require_member_human`, no AI agents): `GET /mutes`, `POST|DELETE /mutes/{user_id}` (mirrors to chat `set_muted` and the feed's optional `mute`/`unmute`; a block keeps the chat mute and vice versa; publishes `moderation.muted`/`moderation.unmuted`); `GET /restricts`, `POST|DELETE /restricts/{user_id}` (silent: no event, no notification); `GET /muted-words`, `POST /muted-words {phrase, duration: 1d|7d|30d|forever}`, `DELETE /muted-words/{id}` (max 200, lower-cased, whole-word match; pushed to the feed engine with the optional `set_filters`); `GET|PUT /contact-prefs {allow: everyone|fields|groups|nobody, outside: filter|refuse}` (+ `limited` for younger members); `GET /reports/mine` (status received|in_review|resolved and outcome no_action|warning|content_removed|account_action; never moderator identities or notes). `GET /blocks` now also returns `display_name`.
- Younger members (passed the 13+ check, not 18+; `is_minor`, built only on `account.api.is_member/is_adult`): contact prefs default to `groups`; an adult can't request them unless they share a non-self-join group (discuss groups don't count) or are connected, whatever the member's own prefs.

## api.py
`is_blocked(db, a, b) -> bool` (either direction), `blocked_ids(db, user_id) -> set[str]`, `check_text(text) -> (allowed, reasons)`,
`allow_action(db, user_id, action, limit, per_seconds) -> bool` (records on success), `report(db, reporter_id, kind, target_id, reason, details="") -> report_id`,
`export_user_data(db, user_id) -> dict` (now includes `safety`),
`muted_ids(db, uid) -> set`, `restricted_ids(db, uid) -> set`, `muted_words(db, uid) -> list[str]`, `text_is_muted(words, text) -> bool`,
`contact_prefs(db, uid) -> {allow, outside, limited}`, `can_request(db, sender, target) -> (bool, code)` (False: blocked | teen_protection | not_accepting; True: filtered | ok),
`is_minor(db, uid) -> bool` (the one place this rule lives), `share_group(db, a, b)`, `teen_pair_allowed(db, a, b)`, `TEEN_MESSAGE`.

## Events
Publishes: `moderation.blocked`/`moderation.unblocked` {blocker_id, blocked_id}, `user.banned` {user_id, kind: suspend|ban, action_id, by},
`user.unbanned` {user_id, by}, `moderation.content_removed` {kind, target_id, user_id} (the bridge deletes the chat message or feed status in the engine; failures publish `bridge.removal_failed`), `moderation.report_created`, `notify` (warnings, decisions).
Consumes: `chat.message` {message_id, user_id, text}, `feed.status` {status_id, user_id, text} (failing text opens one auto report; only reason codes are stored, never the text), `user.deleted` {user_id} (drops blocks, mutes, restricts, muted words, contact prefs and rate events, detaches reporter from reports).

## Filter (`filter.py`, `wordlist.txt`)
Conservative tripwire: short seed wordlist (extend via `AGORA_MODERATION_WORDLIST`), repeated links, repeated-text flooding, contact harvesting
(contact + "move to another app", or 2+ contact kinds; a lone email/phone is allowed). `set_classifier(fn)` plugs in an ML/LLM classifier; off by default.

## Notes and stubs
- Suspend and ban both set `User.status="banned"` (core auth rejects it everywhere except `GET /me/actions` and `POST /actions/{id}/appeal`, which use `get_principal_allow_banned`); `ModAction.kind` keeps the difference. Unban sets `active`.
- Banned users cannot authenticate, so they cannot reach the appeal route. Needs a core change: let `get_principal` pass banned users on
  `/v1/moderation/me/actions` and `/v1/moderation/actions/*/appeal` (or use the contact email in the interim). Warn/remove appeals work.
- Bridges have no unblock-on-Mastodon or reactivate-on-Zulip call; unblock/unban only unmute on Zulip and reset Agora state.
- `remove_content` only publishes an event; the chat/feed bridges have no delete method yet.
