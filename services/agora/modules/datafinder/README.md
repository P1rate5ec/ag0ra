# datafinder: "Who Has This Data?"

A no-names search across groups' private data catalogues (descriptors only; no data is ever uploaded).

1. A group member registers a **data card**: modality, organism/material, size bucket (small | medium | large |
   very_large), conditions, access terms (open | on_request | collaboration | paid | restricted), rights status
   (group | institution | unclear). Only members see their group's cards (with ids).
2. A searcher gets a **count and anonymised descriptors** (modality, organism, size, conditions, access terms) with an
   opaque per-search `ref`; never the group, the card id or a score. The searcher's own groups and groups with a member
   in a block relation with the searcher are excluded. Search = embedding similarity of the query to the card
   descriptors, plus optional modality/organism substring filters.
3. `request` on a `ref` sends a **Doorman request** to that group's inbox (members only; the message is flagged
   untrusted; the searcher's name/persona is shown so the group can decide).
4. A **human** member decides: reveal (the searcher then sees the group's id/name and a private conversation group
   of kind `datafinder_conversation` is opened with the decider and searcher) or decline (the searcher sees only
   "declined").
5. Optional: after reveal a member proposes a draft deal via `escrow.api.create_deal` (purpose `dataset`, one
   `both_sign_off` milestone, group member as seller, searcher as buyer). Test mode only; Agora never holds funds.

Limits: 10 searches and 10 requests per searcher per 24 h; at most 20 results per search.

## Routes (`/v1/datafinder`)
- `POST|GET /groups/{gid}/cards` (member); `DELETE /cards/{id}` (member)
- `POST /search` {text, modality?, organism?}
- `POST /hits/{ref}/request` {message} (human, the searcher who got the ref); `GET /requests` (my requests)
- `GET /groups/{gid}/requests` (member) - Doorman inbox
- `POST /requests/{id}/decide` {reveal} (human member); `POST /requests/{id}/deal` {title, amount_minor, currency}

## api.py
- `search_datasets(db, searcher_id, text, modality=None, organism=None) -> dict`

## Events
Publishes only `notify` (datafinder.request, datafinder.revealed). Consumes none.

## Known limits
- A unique descriptor (rare organism + modality) can identify a group even without a name; groups should keep
  descriptors coarse. Rights: the university often holds the right to licence data (see NEEDS_HUMAN).
- No AI drafting in the Doorman yet (the human sees the request directly).
