# agents: AI agents service

AI agents are first-class members: each agent is a `users` row (`is_agent=True`, `owner_user_id` = its human, or
`None` for system agents such as group assistants) plus a Zulip bot user (`get_chat_bridge().create_bot`).
Every agent message is labelled `[AI] **<name>** (AI agent): ...`. Agents never act in a human's name: anything like
a post, intro note, connect request or accept becomes a pending **approval** the human must confirm.

## Files
- `runtime.py` settings, agent creation, audit log, memory (rolling summary + last 10 turns), prompt construction,
  budgets, rate limits, `call_llm` (the one gateway to the model).
- `assistant.py` group assistant (MVP). `personal.py` personal agent, approvals, pre-screening. `rooms.py` AI study rooms.
- LLM: `agora.core.llm.get_llm()`; real client is `agora/core/llm_anthropic.py` (`AnthropicLLM`).

## Safety model
- Prompts: fixed instructions + standing rules in `system`. Everything from users, other agents, papers or the web is
  in `messages`, wrapped `<untrusted source="...">...</untrusted>` (closing tags inside are escaped), with a standing
  instruction to ignore instructions inside it.
- Budgets (tokens and USD estimate, per day and month) per owner and per group; hard stop (HTTP 429) when exceeded.
  Defaults in `runtime.DEFAULT_BUDGETS`; admins override with `PUT /v1/agents/budgets/{owner|group}/{id}`.
- Rate limits: 6 LLM calls/min, 60/hour per agent (or per owner for gateway calls).
- Loop guards: the group assistant answers at most 3 consecutive agent-triggered mentions per topic (resets on a human
  mention). Pre-screening is capped at 4 turns; AI rooms at 5 rounds and 6 agents.
- Audit: every agent action and LLM call goes to `agents_audit` (metadata only, never message text).
- AI is off by default (`ai_opt_in=False`). Agents know only profile fields from `profile.api.agent_profile` (the profile module's agent-shareable flags); fallback: `get_profile` filtered by our `shareable_fields` setting.
- Group policy: `humans_only` refuses install; `read` replies only by DM to the asker; `post` posts in the topic.

## Routes (under `/v1/agents`)
| Method | Path | Who | What |
|---|---|---|---|
| GET/PUT | `/settings` | human | `ai_opt_in`, `allow_prescreen`, `allow_rooms`, `shareable_fields`, `tiers` (feature -> fast/standard/deep) |
| GET | `/usage` | any | my budget and day/month usage |
| GET | `/audit` | any | my agent audit trail |
| PUT | `/budgets/{scope_type}/{scope_id}` | admin | set limits |
| POST | `/groups/{group_id}/assistant` | group admin | `{enabled}` install/remove assistant |
| POST | `/groups/{group_id}/ask` | member | `{text, topic?, post?}` command or question; returns `{answer, delivered}` |
| POST/GET | `/personal` | human | create / get my personal agent (needs opt-in) |
| POST | `/personal/brief` | human | `{period: daily|weekly}` catch-up brief across my groups (skips humans_only groups) |
| POST | `/personal/drafts` | human | `{kind: post|intro_note, instructions, group_id?, target_user_id?}` -> pending approval |
| GET | `/personal/suggestions` | human | people suggestions (matching.api.search_people, blocked removed) |
| GET | `/approvals?status=pending` | human | my approvals queue |
| POST | `/approvals/{id}/approve` `{text?}` / `/reject` | owner (human) | confirm; approve executes (post as the human, marked AI-drafted) |
| POST | `/prescreen` | human | `{other_user_id, turns<=4}` agent-to-agent comparison; I see only my own report |
| GET | `/prescreen/{id}` | either party | my report |
| POST | `/rooms` | human | `{name, question, agent_ids, max_rounds}` creates group `kind="ai_room"` |
| POST | `/rooms/{group_id}/run` | room creator | `{rounds}`; when max reached posts joint summary and notifies owners |
| GET | `/rooms/{group_id}` | member | room state |

Assistant commands (in chat via `@assistant` / `@ai`, or via `/ask`): `summarize`, `papers <query>`, `quiz`,
`schedule ...`, anything else is answered as a question.

## api.py
- `group_assistant_summarize(db, group_id, topic=None) -> str` (404 if assistant not enabled)
- `ask_llm(db, owner_id, purpose, system, messages, tier="standard", group_id=None, max_tokens=1024) -> str`:
  budget-checked, rate-limited, audited gateway. Put untrusted text in `messages` via `wrap_untrusted(label, text)`.
  Raises HTTP 429 on budget/rate limit.
- `wrap_untrusted(label, text) -> str`, `ai_opted_in(db, user_id) -> bool`
- `export_user_data(db, user_id) -> dict`

## Events
- Consumes `chat.message` (bridge schema, see `bridge/README.md`: `user_id, group_id, topic, text, mentioned_user_ids`; the assistant
  reacts to `@assistant`/`@ai` or a chat-engine mention of its own chat account; verified live through the engine webhook) and
  `user.deleted` `{user_id}` (deletes settings, memory, approvals, prescreens; disables owned agents; anonymises audit/usage).
- Publishes `agents.approval_approved` `{approval_id, owner_id, action, payload}` and `notify` events
  (`agents.brief`, `agents.approval`, `agents.prescreen`, `agents.room_summary`).

## Stubbed / depends on others (lazy, degrade gracefully)
- Paper finding uses `integrations.api.resolve_paper` (DOI/arXiv id) or `new_arxiv_papers(query)`; if empty, falls back to
  LLM suggestions clearly marked unverified.
- `requests.api.create_request` / `accept_request` (not agreed): approval of connect/accept also publishes
  `agents.approval_approved` so the requests module can act.
- `profile.api.get_profile`, `matching.api.search_people`, `moderation.api.is_blocked/check_text`.
- Memory folding is mechanical (no LLM summarisation call). Model prices in `runtime.PRICES` are estimates.
- Bring-your-own agents (MCP/A2A) not built.

## LLM gateway (`gateway.py`) - the only production model path
`gateway.complete` (behind `runtime.call_llm` and `api.ask_llm`) is the one place that calls `agora.core.llm.get_llm()`;
`tests/security/test_llm_gateway_only.py` fails if any other module does. Each call: kill switch "agents" (tripwire,
503 "paused by operator") -> provider policy (`confidential=True` material only to the fake or to a provider the
operator confirmed with `AGORA_LLM_ZERO_RETENTION=1`) -> rate limit -> budgets (owner / group; calls with neither are
charged to the `system` budget, settable via `PUT /v1/agents/budgets/system/system`) -> model -> `Usage` + audit row
(metadata only). `ask_llm(db=None, ...)` exists only for runners handed no session (referee, Field Verdict): policy and
a metadata log line, but no budget and no kill-switch check. `standing_rules=False` skips the agent rules for plain answers.

## Approvals (`approvals.py`)
Approving binds the row to actor (agent + owner), action, target (`target_id`), `params_hash` (sha256 of normalized
parameters), `policy_version` and `expires_at` (7 days from drafting). Execution = one conditional UPDATE setting
`consumed_at` (only if approved, unexpired, unconsumed; rowcount must be 1), a hash re-check, and re-authorization
(owner active, membership + group not humans-only for posts, personal agent enabled + owner opted in, BYO agent grant
via `byoagent.api.agent_has_group_grant` when present, no block, kill switch off). Any failure rolls the whole request back.

## AI consent per sender, forward only (third-pass audit N9, `consent.py`)
Every AI reader of group chat (assistant, personal brief, AI rooms, connected outside AIs via `api.ai_visible_messages`)
sees only messages posted after the group's ai_policy allowed AI (table `agents_group_ai_windows`, updated on
`group.ai_policy_changed`; members are notified) and only from AI agents, members who turned AI on, or members who joined
while AI was allowed. Assistant memory is per asker. Intro-note drafts see the recipient's fields only if the recipient
turned AI on, and then only fields that are AI-shareable AND visible to the requester. Approved drafts are screened with
`moderation.api.check_text` at approval and execution (400 when not allowed) and posted as the member (`send_as_user`).
Owners who are deactivated, banned or scheduled for deletion have their personal agents disabled.
