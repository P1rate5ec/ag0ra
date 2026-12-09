# chatfilter

Teen protection for messages typed in the chat engine (audit C3). No routes, no tables, no `api.py`.

Chat messages reach Agora as `chat.message` (bridge: outgoing webhook + poller; the realm's DM restriction,
`bridge/realm_policy.py`, makes every DM include the bridge bot, so the poller sees every DM and every group channel).
The moderation module already runs `moderation.api.check_text` on each one and opens an auto queue item when it fails
(flag only; adults' speech is not removed by the filter). This module adds one rule:

- the sender is an adult Agora member, at least one OTHER human in the conversation (DM participants, or the group's
  human members for a channel) is a younger member (`moderation.api.is_minor`), and the filter matched a severe reason
  (`contact_harvesting`, a `wordlist:` entry, or a `classifier:` label when a classifier is plugged in)
- then: the message is deleted in the engine through the side-effect outbox (`chatfilter.hide_message`, after commit,
  retried by the worker), a moderator report with reason `minor` is filed (details: sender id and reason codes, never
  the text), and each younger member gets a `chat.hidden` notification without the text.

Spam-only matches, messages among adults, and messages sent by younger members keep the flag-only policy.

## Events
Consumes `chat.message`. Publishes `chatfilter.hidden` {message_id, sender_id, source: "teen_rule"}, `notify`,
`moderation.report_created` (via `moderation.api.report`). Side-effect kind: `chatfilter.hide_message` {message_id}.
