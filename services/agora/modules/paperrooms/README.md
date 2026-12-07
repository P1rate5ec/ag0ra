# paperrooms

Paper Rooms on autopilot (Standout 5), live translation (13) and living literature maps (11).

## Routes (all under /v1/paperrooms, auth required)
- `POST /` {identifier, audience: "mine"|"network"} create or reuse the room for a DOI/arXiv link or id. Returns the room view + `created`.
- `GET /` my rooms. `GET /{id}` room page (paper, AI summary, questions, code/data links, network citers, members). Non-members get 404.
- `POST /{id}/join` (humans; only if connected to the room creator), `POST /{id}/leave`, `POST /{id}/regenerate` (429 within 5 min).
- `POST /translate` {text, target_language} -> {original, translation, ai_generated}. Original always returned.
- Clubs: `POST /clubs` (group admin; cadence weekly|biweekly|monthly, duration_min, window_days, wake_start/wake_end local hours),
  `GET /clubs/{id}`, `POST /clubs/{id}/papers` (queue a paper), `POST|DELETE /clubs/papers/{paper_id}/vote` (humans),
  `POST /clubs/{id}/schedule` (group admin, schedule the next session now), `POST /clubs/run-due` (admin: runs the job).
- `GET /maps/{group_id}` literature map for a group (members only): nodes = the group's papers (paper room + club queue),
  edges = citations among them (from metadata `references`), per node `wrote` (via `integrations.api.works_for` DOIs), `read`, `proposed_by`.

## api.py
- `room_for_paper(db, identifier, creator_id) -> dict` (room view + `created`)
- `export_user_data(db, user_id) -> dict`
- `schedule_due_sessions(db, now=None) -> {"scheduled","reminders","closed"}`: JOB, run every ~15 min from the scheduler/worker.
  Idempotent: closes finished sessions, schedules the next one (when within 7 days of due), sends 24h and 1h reminders.

## Behaviour notes
- Scheduler: 30-minute slot grid in the candidate window; a slot suits a member when the whole session is inside their local waking
  hours (profile timezone via `profile.api.get_profile`, default UTC; `zoneinfo`, DST-correct). Score = sum of (1 + times the member
  was previously left out), so the burden rotates when no slot suits everyone. Next session posted to the group with a token-free Agora call link (`meeting.py`: `/meet/journalclub/<session_id>`, meet kind `journalclub`, signed per member when opened) and
  the most-voted queued paper.
- "Who in your network cited or wrote it" is computed per viewer (`integrations.api.cited_by_users` filtered by
  `requests.api.connections_of`, blocks removed) and is never posted into the room chat.
- Paper text and user text only ever go in LLM `messages`. AI output is labelled.

## Depends on (lazy, degrade gracefully)
`integrations.api.resolve_paper / cited_by_users / works_for`, `profile.api.get_profile`, `requests.api.connections_of`,
`moderation.api.is_blocked`. Without `resolve_paper` the room is built from the identifier alone (see `resolver.py`; `FakePaperResolver` for tests).

## Events / stubs
Publishes none itself (core `group.created`, `notify` via core). Consumes none. No real Crossref/arXiv client here: metadata comes from
`integrations.api.resolve_paper`. `agents.api.ask_llm` budget check is not wired (signature unknown); `get_llm()` is used directly.
