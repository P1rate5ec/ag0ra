# rosetta: Blind Spot Report

At signup (or any time) shows up to 3 places where another field solved a problem like yours under another
name, each with a real paper and a living person. Works with nobody else on the network: the person falls back
to the paper's corresponding author (name plus public ORCID/OpenAlex page, never an email).

## Pipeline (`service.py`)
1. Profile text, open questions and imported works (`profile.api`, `integrations.api.works_for`) -> LLM
   (`agents.api.ask_llm`, untrusted text wrapped in the user message) extracts up to 4 neutral problem descriptions.
   Fallback without a usable LLM answer: the user's own open questions.
2. LLM reformulates each as field-independent queries; `search.get_client().search(query, exclude_fields)` finds works
   (OpenAlex `/works?search=`; unverified against the live API). `AGORA_ROSETTA_SEARCH`: `auto` (default; OpenAlex
   only with `AGORA_INTEGRATIONS_LIVE=1`, otherwise an offline empty fake) | `openalex` | `fake`. Own fields are excluded again client-side.
3. LLM picks among the returned candidates and writes "what you call X, they call Y". **Any id not returned by the
   search client is dropped**; DOI/OpenAlex id in the report always comes from the client.
4. Person: `matching.api.search_people` (not blocked, visible profile) else the corresponding author's public pages.
Items are `status: "suggested"` (no confirmation flow yet).

## Routes (under /v1/rosetta)
- `GET /report` (human) own report. Only for members who opted in to AI features (`agents.api.ai_opted_in`):
  without it nothing is generated and the answer is `{items: [], needs_ai_opt_in: true, notice}`. With it: generated
  on first call; a stale report is refreshed when the last run is over 6 h old
- `POST /report/regenerate` (human, opted in, else 403) max 3 runs per rolling 24 h, else 429
- `POST /feedback` {item_key, verdict: useful|not_new|wrong} own report items only

## api.py
- `blind_spot_report(db, user_id) -> dict | None` (None without AI opt-in), `export_user_data(db, user_id)`, `delete_user_data(db, user_id)`

## Events
Consumes `profile.updated` (marks report stale; regeneration is on next read, never in the event), `user.deleted`.
Publishes none. Tables: `rosetta_reports`, `rosetta_feedback`.

## Not done
Two-person confirmation of bridges; a periodic precompute job; a real OpenAlex field-id filter on the server side.
