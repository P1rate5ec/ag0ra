# meet

Issues signed Jitsi join links per viewer, at view time. Jitsi accepts only JWTs signed with
`AGORA_JITSI_APP_SECRET`, and a token must never sit in a chat message or a DB row, so modules store or post the
token-free Agora link `core.meetings.agora_link(kind, ref)` (`{AGORA_WEB_URL}/meet/{kind}/{ref}`); the web page there
calls this route with the member's session and redirects to the returned `url`.

## Routes
- `GET /v1/meet/{kind}/{ref}` (human members only) -> `{url, room, signed, expires_in_s, moderator, kind}`.
  404 for unknown kinds, unknown refs and members who may not join (same answer). `Cache-Control: no-store`.

## Kinds (resolvers registered with `core.meetings.register_resolver`)
- `interview` (`requests/service.py`): participants of the interview; a group-interview newcomer is not moderator.
- `skillswap` (`bots/builtin/skillswap.py`): the swap's teacher and learner, while group members.
- `journalclub` (`paperrooms/meeting.py`): current members of the club's group; group admins moderate.
- `readinggroup` (`bots/builtin/reading.py`): group members once a session is confirmed; proposer and admins moderate.
- `chat` (`meet/chat_calls.py`): the chat engine's call button (third-pass audit N7). The engine's `JITSI_SERVER_URL` is
  `https://app.<DOMAIN>/meet/chat` (compose; pinned per organization by `bridge/realm_policy.py`), so its links are
  `/meet/chat/<6-20 digits>`. Any active, age-checked human member with the link may join; room = HMAC of the id
  (prefix `chat-`); nobody is moderator by token. Media always goes through Agora's videobridge (Jitsi P2P is off).

Over My Shoulder signs in its own session route (`overmyshoulder/jitsi.py`, same signer).

## api.py
None. Events: none.
