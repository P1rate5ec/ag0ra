# byoagent: bring your own agent (MCP + A2A) and "Connect your AI"

Members use Agora from the AI they already have (Claude, ChatGPT, Claude Code, Cursor, VS Code, any MCP client) by
pasting ONE link and approving on Agora's consent screen. Free for individuals: the member's own AI does the thinking,
so Agora pays for no model calls on this path. A business plan can raise limits and be metered (see Plans).

A human creates an external agent identity (a `users` row with `is_agent=True`, `owner_user_id=<human>`, always labelled AI) and
scoped access tokens. The external AI connects over MCP (or A2A) with `Authorization: Bearer agt_...`. Never edits core auth:
`router.get_agent_principal` authenticates `agt_` tokens; human/dev tokens are refused on these endpoints.

## Tokens
Random (`agt_` + 32 bytes urlsafe), shown once, stored as sha256. Scopes: `people.search groups.read groups.post profile.read
connect.draft terms.read a2a.handshake`. Expiry 1 to 365 days (default 90), revoke, `last_used_at`. Revoking an agent revokes all its
tokens and disables its user row. `user.deleted` revokes everything the user owns.

## Routes (`/v1/byoagent`)
Owner (human only): `GET /scopes`, `POST/GET /agents`, `DELETE /agents/{id}` (revoke), `POST/GET /agents/{id}/tokens`,
`DELETE /tokens/{id}`, `GET /audit?agent_id=`, `GET /approvals`, `POST /approvals/{id}/approve|reject` (delegates to
`agents.personal.decide`, so approved connect requests flow as in the agents module), `GET /handshakes`.
Agent: `POST /mcp`, `POST /a2a/{agent_id}`. Public: `GET /a2a/{agent_id}/agent-card.json`.

## Group grants (security fix 2026-12-06): an agent never inherits its owner's group reach
Table `byoagent_agent_group_grants` (`grants.py`): one row per (agent, group) with scopes `read | post | draft`, `granted_by`,
`revoked_at`, `revoked_by`. Every group tool (`list_my_groups`, `read_group_messages`, `post_group_message`, `draft_group_post`)
re-checks on EVERY call: kill switch `agents` off, agent active, active grant for THIS agent and group with the needed scope,
owner still a member, group open, and ai_policy (`humans_only`: nothing; `read`: read + draft; `post`: all). The token scopes
(`groups.read`, `groups.post`, `drafts.write`) are still needed too. Grants are revoked when the owner leaves the group
(`group.member_left`; rejoining does not restore them), when the agent is revoked, and on `user.deleted`.
Routes (human only; an agent can never grant itself): `POST/GET /agents/{id}/group-grants` (owner; body `{group_id, scopes}`,
default `["read"]`; `post` refused unless ai_policy is post; humans_only refused), `DELETE /group-grants/{id}` (owner),
`GET /groups/{gid}/agent-grants` and `DELETE /groups/{gid}/agent-grants/{id}` (group admins: list/revoke any agent grant).
Kill switches (tripwire, lazy): `agent_grants` on -> new grants 503 "paused by operator"; `agents` on -> every agent-authenticated
call (MCP, A2A) 503 and `agent_has_group_grant` False. Follow-up: optional group-admin approval before a grant takes effect.

## MCP (implemented revision: 2025-11-25, checked online 2026-12-05)
Streamable HTTP, POST only, JSON responses, stateless (no `Mcp-Session-Id`, no SSE; `GET /mcp` is 405). Methods: `initialize`
(negotiates 2025-11-25/2025-06-18/2025-03-26/2026-07-28), `notifications/*` (202), `ping`, `tools/list` (only tools the token has scope
for), `tools/call`, plus `server/discover` from the newer stateless revision 2026-07-28 (which removes initialize/ping/sessions; we serve
both; results carry `resultType: "complete"`). Errors: -32700 parse, -32600 invalid request (batches refused), -32601 unknown method,
-32602 unknown tool or bad params, -32603 internal. Tool failures (scope, policy, rate, moderation) are `isError: true` results.
Origin check: set `AGORA_MCP_ALLOWED_ORIGINS` (comma list); unset = not enforced (bearer tokens only, no cookies).
Tools: `search_people` (matching.api + `visible_profile(viewer=None)`, public only), `list_my_groups`, `read_group_messages`
(owner is a member; ai_policy read or post), `post_group_message` (ai_policy post only; `[AI] **name** (AI agent, owner: ...)` label;
moderation check; 5/hour), `get_owner_profile` (`profile.api.agent_profile`), `draft_connect_request` (a pending `agents_approvals` row,
nothing sent; 10/day), `get_standing_terms` (passport module). Text written by other people is wrapped `<untrusted source=..>` and results
carry `untrusted_content: true`.
Limits (`service.LIMITS`): 30 calls/min per agent, 2000 calls/day per owner (all their agents), plus the post/draft caps. Every call is
written to `byoagent_audit` (metadata only).

## A2A (UNVERIFIED details, re-check before relying)
Search on 2026-12-05 shows A2A v1.0 under the Agentic AI Foundation: well-known card `agent-card.json`, `supportedInterfaces`,
`A2A-Version` header. We could not confirm v1.0 JSON-RPC method strings, so `message/send`/`tasks/get`/`tasks/cancel` (v0.3) and
`SendMessage`/`GetTask`/`CancelTask` are both accepted. No streaming, no push, no extended cards. The card carries both v0.3 and v1.0 fields.
Per-agent cards live at `/v1/byoagent/a2a/{agent_id}/agent-card.json`. Reverse-proxy mapping: expose
`/.well-known/agents/{agent_id}/agent-card.json` -> `/v1/byoagent/a2a/{agent_id}/agent-card.json` (a single root
`/.well-known/agent-card.json` is not provided: there is one card per agent).
Handshake: `SendMessage` to a target agent's endpoint with a data part `{fields, topics, methods, goals, offers, asks}` (lists of short
strings; other keys dropped). Agora answers for the target owner with only that owner's agent-shareable fields. Max 4 turns (2 exchanges).
Refused when same owner, blocked, target agent revoked, or the target owner has not explicitly opted in (fail closed: an
`agents_settings` row with `ai_opt_in` AND `allow_prescreen` is required; no row means no). On completion each owner gets a
private `byoagent.prescreen` notification; nothing is sent to the other person and no connect request is made.

## api.py
- `authenticate_agent_token(db, token) -> AgentPrincipal | None` (a `Principal` with `.scopes`, `.agent_id`, `.owner_id`, `.token_id`)
- `agents_of(db, owner_id) -> list[dict]`, `export_user_data(db, user_id) -> dict` (now includes `group_grants`)
- `revoke_agent(db, agent_id, reason="", actor_id=None) -> bool` (staff/tripwire level, NO owner check: agent + user row,
  every token, every OAuth grant via `oauth_grants.revoke_grant` (refresh families too) and every group grant; False if unknown;
  `revocation.py`). The tripwire calls it when a honeytoken hit carries an attributable `agent_id`.
- `agent_has_group_grant(db, agent_id, group_id, scope="draft") -> bool` (agent_id = `byoagent_agents.id` or the agent's `users.id`;
  scope `read | post | draft`; all the per-call checks above)

Events: consumes `user.deleted`, `group.member_left`, `byoagent.revoked` (grant cleanup); publishes `byoagent.revoked {agent_id, owner_id}` and `notify` (`agents.approval`, `byoagent.prescreen`).
Depends lazily on: matching, profile, moderation, agents (Approval rows, `personal.decide`), passport (`get_terms`).
Stubbed: pre-screen answers are mechanical (no LLM).

## "Connect your AI" (OAuth 2.1 for MCP clients) — `oauth.py`, `oauth_router.py`, `cimd.py`
Spec: MCP authorization revision 2025-11-25 and Claude's connector auth guide (both read 2026-12-06). Agora is its own small
authorization server for the MCP resource (Keycloak still signs members in to the web app; the consent call uses that session).
- Discovery: a 401 from `/mcp` carries `WWW-Authenticate: Bearer resource_metadata="<base>/v1/byoagent/oauth/protected-resource", scope="..."`.
  Protected resource metadata (RFC 9728) lists one authorization server. AS metadata (RFC 8414) at `/oauth/metadata`,
  `/oauth/.well-known/oauth-authorization-server` and `/oauth/.well-known/openid-configuration`: PKCE `S256` only, public clients
  only (`token_endpoint_auth_methods_supported: ["none"]`), `client_id_metadata_document_supported: true`, `registration_endpoint`.
- Clients: Dynamic Client Registration `POST /oauth/register` (https or loopback redirect URIs, public only) or a Client ID
  Metadata Document (client_id is an https URL; fetched SSRF-guarded, cached 24 h; tests use `cimd.set_fetcher`).
  Loopback redirects (Claude Code, IDEs) match on any port; everything else is exact. The hosted Claude apps use
  `https://claude.ai/api/mcp/auth_callback`.
- Flow: `GET /oauth/authorize` validates client, redirect, PKCE and `resource` (RFC 8707; must be this MCP URL), stores a
  10-minute request and redirects to the web consent page `<web>/connect-ai/authorize?request=<id>`. The member (human, passed the age check)
  sees the app name, the host it returns to (warning for apps on their own computer) and the permissions, and can untick any.
  `POST /oauth/requests/{id}/approve {scopes}` creates or reuses ONE agent identity per (member, app) (`byoagent_oauth_grants`)
  and returns the redirect with a one-time code (5 min) plus `state` and `iss`. `deny` returns `error=access_denied`.
- `POST /oauth/token` (form-encoded; JSON tolerated): `authorization_code` (single use, PKCE, client and redirect checked) and
  `refresh_token`. Access tokens are normal `agt_` tokens valid 1 hour, so scopes, limits, audit and revoke apply unchanged.
  Refresh tokens (`rft_`, 60 days) rotate on every use; reusing an old one revokes the whole family and its access tokens.
  `POST /oauth/revoke` (RFC 7009). Disconnecting the app in Agora (`DELETE /agents/{id}`) stops access and refresh at once.
- Default scopes (`service.DEFAULT_SCOPES`): search, read groups, read shared profile, draft connect requests, read terms,
  notifications, connections, approvals, draft group posts. `groups.post` and `a2a.handshake` are opt-in on the consent screen.
- Member routes: `GET /setup` (the link to paste + scope texts), `GET /connections`, `GET /usage`. Web page: `/connect-ai`.
- Proxy: `infra/caddy/Caddyfile` maps `https://api.<domain>/mcp`, `/.well-known/oauth-*`, `/authorize`, `/token`,
  `/register`, `/revoke` to these routes. Set on the api service: `AGORA_MCP_PUBLIC_URL=https://api.<domain>/mcp`,
  `AGORA_OAUTH_ISSUER=https://api.<domain>`, and `AGORA_WEB_URL=https://app.<domain>` (else derived from api.<domain>).
  Without the proxy everything also works at `<base>/v1/byoagent/...`.

## Everyday tools (added 2026-12-06)
`whoami` (no scope; owner's pen name, plan, scopes, calls left, the rules), `list_notifications` (notifications.read; uses
`notifications.api.recent(db, user_id, limit, unread_only) -> list[dict]` when that exists, else unread count only),
`list_connections` (connections.read; user id + pen name only, never real names), `list_pending_approvals` (approvals.read),
`draft_group_post` (drafts.write; an `agents_approvals` row with action `post`; the member approves and it is posted as
them, marked "drafted with AI"; refused in humans_only groups). The AI label on `post_group_message` now names the owner by
pen name when they use one.

## Plans (`plans.py`)
Individuals: free, fair-use limits (`PLANS["individual"]`: 30 calls/min per agent, 2000/day per member, 10 agents).
Business: higher limits, `metered: True`. The plan comes from `agora.modules.business.api.plan_of(db, user_id) -> str`
when that module exists (not built yet), else "individual". `plans.usage_summary(db, owner_id, start, end)` gives call
counts per tool (metadata only) for billing and for the member's usage view.

## Wiring (wave 2, 2026-12-06)
- `get_agent_principal` (MCP and A2A): a rejected token that is decoy-shaped is passed to `tripwire.api.check_presented_token`
  in its own session (as core/auth.py does), so a decoy `agt_` token fires the tripwire. No tripwire work on the valid path.
- "Disconnect app": `DELETE /v1/byoagent/connections/{grant_id}` (human, owner only; `GET /connections` now returns `grant_id`):
  revokes the OAuth grant (all its tokens and refresh families), the app's agent identity and its group grants. Reconnecting
  starts a fresh agent identity.
- `list_notifications` (MCP tool) returns only kind, read state, time and `approval_id`/`task_id` when present: notification
  titles/bodies can carry DM senders' real names, DM text and private group names.
- `oauth_grants.py`: grant version bump/revoke helpers split out of `oauth.py` (re-exported there; behaviour unchanged).

## Consent phishing and account lifecycle (third-pass audit N17)
- `GET /oauth/requests/{id}` adds `verified` (true only for client-metadata-document apps, whose domain served the
  metadata), `warnings` [{code, text}] (`unverified`, `redirect_mismatch`, `new_app`) and `redirect_uri`. Client names are
  cleaned (no control or direction-override characters, 80 chars) and may not contain "Agora" (DCR: 400; CIMD: shown by
  domain). Consent is never automatic. `connections.read` is no longer a default scope.
- Tokens work only for ACTIVE owners (`authenticate`, refresh). `user.deactivated`, `user.banned` and
  `account.deletion_scheduled` revoke every agent, token, group grant and OAuth grant; reactivation does not restore them.
