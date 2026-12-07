# handover: "Unfinished Business"

1. **Exit interview.** On `group.member_left` {group_id, user_id} (human leavers only) a private exit interview starts:
   6 structured questions; after a substantial answer to a structured question the AI may ask one follow-up
   (`agents.api.ask_llm`, answers passed as untrusted messages; at most 3 follow-ups; LLM down -> no follow-up).
   The leaver asks for a handover draft (AI, or a plain template from the answers when the LLM is unavailable),
   edits it, and approves or declines. Only the leaver sees the interview; the group sees only the approved document.
2. **Stalled projects.** A group member lists a project privately (title, summary, needed skills, credit offered).
   `match` uses `matching.api.search_people` (excluding members and people blocked by/blocking the lister) and offers it
   to up to 5 people. Matched people see only a redacted teaser (needed skills + credit offered; no title, summary or
   group). The group sees a matched person's identity only after they say they are interested. A member proposes credit
   terms; when the matched person accepts, the agreement is recorded with `ledger.api.log_contribution` (kind `other`,
   recorded by the proposing member on subject = project id, naming the finisher) and only then are details disclosed.
   If the ledger write fails, nothing is disclosed.

## Routes (`/v1/handover`)
- `GET /interviews`, `GET /interviews/{id}` (leaver only)
- `POST /interviews/{id}/answer` {text}; `POST /interviews/{id}/draft`; `PUT /interviews/{id}/draft` {text};
  `POST /interviews/{id}/decide` {approve} (leaver, human)
- `GET /groups/{gid}/handovers` (member) - approved documents only
- `POST|GET /groups/{gid}/stalled` (member); `POST /stalled/{pid}/match` (member);
  `POST /stalled/{pid}/matches/{mid}/terms` {terms} (member)
- `GET /offers`; `POST /offers/{mid}/interest` {interested}; `POST /offers/{mid}/accept` {accept} (matched person)

## api.py
- `start_exit_interview(db, group_id, leaver_id) -> str | None`
- `approved_handovers(db, group_id, viewer_id) -> list[dict]`

## Events
Consumes `group.member_left`. Publishes only `notify` (kinds handover.interview / ready / offer / interest / terms / agreed).

## Not done / stubbed
- Data ownership: the university may own the data; the listing does not check rights (see NEEDS_HUMAN).
- No expiry or reminder for unanswered interviews.
