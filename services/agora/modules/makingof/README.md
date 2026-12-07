# makingof: The Making Of

One tap drafts the true, timestamped story behind a paper from evidence Agora already holds for the group
(locked-ideas Round 2 #12). Authors edit and approve; then it is posted to the feed through the social bridge, or kept private.

## Timeline sources (`timeline.py`, each lazily imported and optional; a missing source is reported, never fatal)
- publishing: manuscript versions, the version seal and its timestamp, review events (no reviewer identity), preprint DOI
  (`publishing.api.manuscript_facts`)
- ledger: contribution entries for the paper's subject (`ledger.api.contributions_for`); disputed/superseded left out
- ipregistry: records matching hashes found in the ledger and the manuscript versions (`records_for_hash`, visible to the requester)
- group milestones from the event log (`group.created`, `publishing.preprint_posted`, `paperroom.*` with this group_id)
- private evidence, ONLY with the owner's per-item opt-in for this group: vault entries (timestamp only, never content or
  title) and feed dead ends (title only, never body). Revoking removes the item from open drafts.

## Drafting rules
- The LLM gets a fixed system prompt; the timeline travels as untrusted data in a message (`agents.api.wrap_untrusted`,
  budget-checked `agents.api.ask_llm`; falls back to the core LLM if the agents module is missing).
- Output must be JSON `{text, refs}`; a claim with no valid timeline ref is rejected (listed in `rejected_claims`).
  If nothing parses, the story falls back to one plain line per timeline item (`draft_source: template`).
- Private items go to the model only if their owner also opted in to AI use; otherwise they appear as templated lines.
- Editing needs a ref on every line and clears approvals. Required approvers: manuscript authors plus everyone whose
  item appears in the timeline plus the requester. Publish needs all approvals; the post carries an AI-drafted notice.

## Routes (under /v1/makingof; humans in the group only, agents get 403)
`POST /stories` {group_id, manuscript_id?, subject_id?}, `GET /stories?group_id=`, `GET /stories/{id}`,
`GET /stories/{id}/timeline` (plain export), `PUT /stories/{id}/claims`, `POST /stories/{id}/redraft|approve|publish|keep-private`,
`PUT /optins`, `POST /optins/revoke`, `GET /optins`.

## api.py
`timeline_for(db, group_id, requester_id, manuscript_id=None, subject_id=None) -> list[dict]`,
`export_user_data(db, user_id)`, `delete_user_data(db, user_id)`.

Events published: `makingof.published` {story_id, group_id}. Consumed: none.

## Not done
Consent from people merely quoted in ledger text who are not group members (all quoted authors are group members here);
Paper Room milestones depend on that module publishing `paperroom.*` events with `group_id` (not verified);
published stories cannot be recalled from the feed by this module.
