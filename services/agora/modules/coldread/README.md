# coldread

Strangers get 60 seconds with your abstract and write down what they understood.

## Flow
1. Readers opt in with `POST /volunteer` (humans only).
2. Author `POST /submissions` {title, abstract (200-4000 chars), target: anyone | outside_field | field, target_field}. The server first seals the abstract hash (`seal.api.seal_hash`) so the author has a priority timestamp, then invites volunteers who are not the author, not in any of the author's groups, not connected to them, not blocked, and (per target) outside or inside the field (`matching.api.fields_of`). Readers wanted = min(5, 2 + reads the author has given): "give three, get five". Limits: 3 submissions/author/day, 5 opens/reader/day, 3 open invitations/reader.
3. Reader sees only an invitation (no text). `POST /reads/{id}/open` {ack_confidentiality: true} serves the text **once** and starts a server-side 60 s window. `POST /reads/{id}/answer` {about, found, matters, confused} is refused (403) until the window closes, accepted once, and only within 30 minutes of opening. The text is never re-served (409); `GET /invitations` lists an opened read with its `questions` and `answer_deadline` so the answer form survives a reload.
4. Author gets all readings side by side, labelled "Reader N" (no reader ids), private to the author. `POST /submissions/{id}/compare` adds a "meant vs understood" comparison: LLM via `agents.api.ask_llm` (texts wrapped as untrusted; only when the author has opted in to AI) else a keyword heuristic. `POST /submissions/{id}/ai-reader` adds a labelled AI reader (opt-in).
5. `POST /readings/{id}/helpful` {helpful, note}: only a "helpful" mark creates an assist (`assists.api.give`, author to reader). Marking helpful therefore reveals the reader to the author through the thank-you; AI readers earn nothing.

## Confidentiality
Unpublished abstracts: readers must accept the notice before seeing text; readings are private to the author; this cannot technically stop a reader photographing the screen, and says so in the notice. Abstract text is deleted with the submission (`DELETE /submissions/{id}`) or when the author's account is deleted.

## api.py
`maintenance(db, now=None)` (expire stale invitations, refill readers; run hourly or POST `/maintenance` as admin), `export_user_data`, `delete_user_data`.

## Events
Notifies `coldread.invited` and `coldread.reading`; publishes `coldread.assist_failed`. Consumes `user.deleted`.

## Stubbed
Reader matching uses fields only (no embedding ranking). Scheduling of `maintenance` is not wired. Comparison quality is unverified against a real LLM.
