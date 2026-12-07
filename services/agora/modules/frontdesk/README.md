# frontdesk (The Front Desk)

One AI desk per paper, run by its author and loaded with the notes the paper left out. Anyone can ask; what the notes
do not cover goes to the author, whose answer is sent back and can be saved as a note with one tap. Public page per paper.

## Flow
- Create: `POST /v1/frontdesk/desks {identifier}` resolves the paper (`integrations.api.resolve_paper`). Authorship =
  DOI in the user's `works_for` or the user's ORCID among the paper's authors. Otherwise the desk is
  `pending_verification` and is not public or askable until a moderator calls `POST /desks/{id}/verify`.
- Notes: `GET/POST /desks/{id}/notes`, `PATCH/DELETE .../notes/{nid}`. `quotable=false` (default) = private: informs
  answers but is never quoted (prompt rule plus a 7-word verbatim-overlap check that escalates instead of answering).
- Ask: `POST /desks/{id}/ask` (signed-in human) and `POST /public/{slug}/ask` (anonymous allowed; anonymous gets an
  `asker_token`, poll `GET /public/{slug}/questions/{qid}` with header `X-Asker-Token`, or `POST /public/{slug}/questions/{qid}/check {asker_token}` from a browser, since CORS does not allow the custom header). Retrieval = abstract + top notes
  above `AGORA_FRONTDESK_MIN_SIM` (default 0.18). Nothing retrieved: no LLM call, straight to the author. The LLM
  (`agents.api.ask_llm`, charged to the owner; falls back to `get_llm()` only if agents is missing) must output
  `CONFIDENCE: high|medium|low|none` and cite `[N1]`/`[A]`; no valid citation, low or none, owner budget exhausted, or a
  private-note leak all escalate. Question and notes travel only in `messages`, wrapped as untrusted.
- Rate limits (`moderation.api.allow_action`): signed-in 20/h per user; anonymous 8/h per IP hash and 40/h per desk;
  200/h per desk overall. Text goes through `check_text`.
- Queue: `GET /desks/{id}/questions?status=`, `POST .../questions/{qid}/answer {text, save_as_note, note_title, quotable,
  publish}`, `.../save-note`, `.../publish`, `.../dismiss`. States: escalated, resolved, answered, dismissed, hidden.
  Notifies owner + staff with kind `frontdesk.question` (answers to members: `frontdesk.answer`). Settings
  `PATCH /desks/{id} {away, away_message, digest: instant|daily}`; `POST /desks/{id}/digest/send`; leaving away mode flushes
  one digest. `queue.send_due_digests(db)` is the scheduler hook (no scheduler wired).
- Staff (co-authors): `POST/DELETE /desks/{id}/staff`; staff manage notes and the queue; only the owner changes settings.
- Public: `GET /public/{slug}` (no auth; `Cache-Control: public, max-age=60, s-maxage=300`; 404 is `no-store`). Shows
  paper metadata, owner name, AI label, published top questions, join call. Slug = `doi-10-1234-abc` / `arxiv-2101-00001`.
- Stats: `GET /desks/{id}/stats`. Abuse: `POST /public/{slug}/report` (signed-in; goes to `moderation.api.report`, kind
  other, target `frontdesk:desk:<id>` or `frontdesk:question:<id>`); moderators: `/desks/{id}/takedown|restore|verify`,
  `/desks/{id}/questions/{qid}/hide`.
- Every desk answer carries `label` (AI) and `desk_owner.display_name`.

## api.py
`desk_for_paper(db, identifier) -> dict | None`, `export_user_data(db, user_id)`, `delete_user_data(db, user_id)`.
Handler: `user.deleted` deletes the user's desks, notes and questions and detaches them elsewhere.

## Not built
Voice interview of the author, "author approves the first N answers", per-note embeddings refresh job, web/mobile UI.
Anonymous askers cannot be notified (poll with token only).
