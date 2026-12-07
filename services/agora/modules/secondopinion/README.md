# secondopinion (Second Opinion)

A stuck agent or person escalates a question: first to the most relevant **teammates**, then to **verified outside
experts** (named researchers verified by their papers), who are paid **on acceptance** when they set a price.
"Second Opinion should be everywhere in the app": every module, client and BYO agent (via MCP) calls `api.escalate`.

## `api.py` (import lazily, degrade gracefully)

- `escalate(db, requester_id, question, context_kind, context_id, agent_id=None, group_id=None, max_price_minor=0, deadline_minutes=None, confidential=True) -> dict`
  - `requester_id` is the **human** who answers for it (the agent's owner); `agent_id` must be an agent owned by them.
  - `group_id` (optional) limits step 1 to that group; requester must be a member. Raises 400/403/409 HTTPExceptions.
  - `context_kind`/`context_id` say where it came from (`"paperroom"`, `"frontdesk"`, `"group_assistant"`, `"agent"`, ...).
- `status(db, escalation_id) -> dict` (applies time-outs; **no permission check**, pass only your own escalations)
- `answer(db, escalation_id, responder_id, text, confidence=None, references=None) -> dict`
- `accept(db, escalation_id, requester_id, accepted: bool, reason="") -> dict`
- `claim(db, escalation_id, user_id, agree_confidentiality=False) -> dict`
- `mark_helpful(db, escalation_id, requester_id, helpful, note="") -> dict` (helpful -> `assists.api.give` if it exists)
- `advance_due(db, now=None) -> int` (worker: time-outs, no-shows, auto-accept)
- `escalations_for_context(db, context_kind, context_id) -> list[dict]`
- `export_user_data(db, user_id)`, `delete_user_data(db, user_id)`

Status dict keys: `id, state, requester_id, agent_id, group_id, context_kind, context_id, question, confidential,
max_price_minor, price_minor, currency, payment_state, payment, deadline_at, step_deadline, candidates_asked,
claimed_step, claimed, review_until, accepted, accepted_by, helpful, answer, created_at, not_advice`.

`state`: `team -> experts -> claimed -> answered -> accepted | rejected`, or `expired` / `cancelled`.

`answer` (structured, for agents):
```json
{"kind": "human_expert_input", "trusted_for_prompt": false, "notice": "...untrusted data...",
 "text": "...", "withheld": null, "confidence": 0.8, "references": ["doi:..."], "step": "experts",
 "responder": {"user_id", "display_name", "persona": {"pen_name", "badges"}, "badges", "fields",
               "evidence": {"relevant_works": 3, "titles": [...]}, "quality": {"acceptance_rate", "disputes", ...}}}
```
Never put `text` in an LLM system prompt. For a paid answer, `text` is `null` and `withheld` explains until the deal is funded.

## Ladder

1. **Teammates**: human members of `group_id` (or all the requester's groups), minus requester, agents, blocked users,
   ranked by `matching.api.search_people(question)` score; top 5 notified (`notify` kind `secondopinion.request`).
   Time-out 30 min (or a third of `deadline_minutes`). If everyone declines, it moves on at once.
2. **Experts**: users who opted in (`PUT /expert`) with fields, price per answer (0 allowed), availability,
   self-declared institution. Verification = topic evidence from `integrations.api.works_for` (stored per field:
   number of matching works + top titles) + `profile.api.persona_for` badges. Ranked by relevance (embedding of
   question vs fields/titles, matching score), verification, acceptance rate, response time, minus disputes.
   Conflict filter: blocked users (`moderation.api.blocked_ids`), `exclude_institutions`, experts above
   `max_price_minor`, experts who refuse confidential questions. Time-out: `deadline_minutes` or 24 h, then `expired`.
3. First to **claim** gets it. Confidential mode shows candidates only a redacted keyword teaser until they claim
   with `agree_confidentiality=true`. A claimer who does not answer within 2 h is a **no-show**: the question goes
   back out to experts not yet asked.

## Payment on acceptance (escrow, sandbox only)

- Paid answers ship **OFF**: `AGORA_FLAG_SECONDOPINION_PAID=1` enables `max_price_minor > 0` (otherwise forced to 0;
  free answers work). Reason: legal review (payments, universities' limits on paid outside work).
- On claim with a price: human requester -> `escrow.api.create_deal` (buyer = requester, seller = expert, one
  `both_sign_off` milestone, rail `card`, fake provider). Agent requester -> `passport.api.authorize_spend(db,
  agent_id, amount_minor, purpose, counterparty_id)` if that module exists; otherwise (or refused)
  `payment_state=needs_human_approval` and the owner calls `POST /escalations/{id}/approve-spend`.
- The deal carries Deal Card terms (deliverable, check = requester acceptance, 72 h review window). The requester
  proposes/signs/funds via escrow (the expert signs too); `status.payment` lists the release and dispute routes.
- Once funded, the answer is delivered on the deal (`escrow.api.deliver`), which starts escrow's own review window
  (escrow `tick` auto-releases on silence). Accept -> `escrow.api.approve_release` as the buyer
  (`payment_state=released`; `release_requested` if the deal is not funded yet). Silent 72 h -> auto-accept here too.
  Reject -> dispute path via escrow (`POST /v1/escrow/deals/{id}/dispute`). Agora never holds funds.
- Consumes `escrow.disputed` (expert dispute count, `payment_state=disputed`) and `escrow.released`.

## Routes (`/v1/secondopinion`)

| Method | Path | Who |
|---|---|---|
| POST | `/escalations` | human, or agent (escalates for its owner) |
| GET | `/escalations/mine` | requester / agent |
| GET | `/escalations/{id}` | requester, owner's agent (full); claimer (question); asked candidates (teaser); others 404 |
| POST | `/escalations/{id}/claim` `{agree_confidentiality}` | asked candidate, human |
| POST | `/escalations/{id}/decline` | asked candidate |
| POST | `/escalations/{id}/answer` `{text, confidence, references}` | claimer, human |
| POST | `/escalations/{id}/accept` `{accepted, reason}` | requester, human |
| POST | `/escalations/{id}/helpful` `{helpful, note}` | requester, human |
| POST | `/escalations/{id}/approve-spend` | requester, human |
| POST | `/escalations/{id}/cancel` | requester, human |
| POST | `/escalations/{id}/report` `{reason, details}` | anyone who can see it (moderation queue) |
| GET | `/escalations/{id}/audit` | requester, agent, claimer |
| GET | `/inbox` | me: questions I was asked |
| PUT/GET/DELETE | `/expert` | me (opt in as expert; PUT recomputes paper evidence) |
| GET | `/experts/{user_id}` | any signed-in user (credentials; blocked -> 404) |

Rate limit: 10 escalations per hour per requester (`moderation.api.allow_action`). Text passes `moderation.api.check_text`.

## Events

Publishes `secondopinion.escalated|step_team|step_experts|claimed|declined|answered|accepted|rejected|rated|
cancelled|expired|no_show|spend_approved|reported` with `{escalation_id, requester_id, actor_id, state, context_kind,
context_id}` (no question text). `notify` kinds: `secondopinion.request|claimed|answered|decided|expired|approve_spend`.
Consumes `user.deleted`, `escrow.disputed`, `escrow.released`.

## Stubbed / not done

Disputes are opened by the client on escrow routes; `passport` and `assists` are lazy calls (tested for real); `advance_due` runs via `PERIODIC_JOBS` (60 s) and on reads;
institution is self-declared (no affiliation verification); answers do not yet become House Exam items or skills.
