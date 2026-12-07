# tally: "Has Anyone Tried This?"

Ask a question of every relevant group's private records without posting it publicly. Button-only first version.

Flow: asker submits a question (+ method/topic tags) -> relevant groups are picked by embedding similarity of the
question to each group's name/description/topics (`groups.meta.topics` + topics set here; groups can opt out; the
asker's own groups and `interview` groups are skipped; at most 50 groups) -> each group gets it in its **Doorman inbox**,
visible only to its members (the asker stays anonymous to them) -> a member may ask the group's AI for a private draft
note, built from the group's private notes index kept in this module (`agents.api.ask_llm`, question and notes passed as
untrusted messages; no notes, `humans_only` group, budget exhausted or LLM down -> no draft) -> a **human** member
chooses: structured answer (tried yes/no; outcome `worked` / `could_not_reproduce` / `mixed`; optional anonymous note),
just be counted, or stay silent. One decision per group per question.

The asker sees only a no-names tally ("2 tried, 2 couldn't reproduce it"), released once at least K groups responded
(default 3, min 3, max 20). Below K nothing numeric is shown. Never shown: which/how many groups were asked or answered.
Answers are stored without group id, user id or timestamp; notes are shown sorted, unattributed, only above K.
Rate limit: 5 questions per asker per 24 h. Questions and notes pass `moderation.api.check_text`.

## Routes (`/v1/tally`)
- `POST /questions` {text, tags, k} (human) - ask; `GET /questions` mine; `GET /questions/{id}` tally (asker only, else 404)
- `GET /groups/{gid}/inbox` (member) - Doorman inbox
- `POST /inbox/{delivery_id}/draft` (member) - AI draft from the group's notes (labelled as AI)
- `POST /inbox/{delivery_id}/respond` {choice: answer|count|silent, tried, outcome, note} (human member)
- `PUT /groups/{gid}/settings` {opted_out, topics} (group admin)
- `POST|GET /groups/{gid}/notes` (member) - private notes index

## api.py
- `ask_question(db, asker_id, text, tags=None, k=3) -> str` (question id)
- `tally_for(db, question_id, asker_id) -> dict`

## Events
Publishes only `notify` (kinds `tally.question` to receiving group members, `tally.released` to the asker). Consumes none.

## Known limits
- Timing side channel: an asker who knows K and polls can infer when the K-th group answered; with few relevant groups
  "released" itself says something. Tally about a named paper may be legally sensitive (see NEEDS_HUMAN).
- The notes index is typed in by members; it is not a sync of workspace files (workspace content never passes through Agora).
