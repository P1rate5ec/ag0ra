# humanhand: Human Hand Record

An exportable record of what the humans contributed to AI-assisted work, for patents and journals. Spec:
docs/spec/locked-ideas.md, Features built on escrow and IP > 4.

**Evidence only.** Every response says it is not legal advice, not a patent or copyright registration;
inventorship and authorship are legal or editorial determinations (patent agent/attorney, office, court,
journal), not Agora's; it cannot override university/employer/funder rights; and it may be disclosed in a lawsuit
(the record may show the AI did most of the work: the spec's main risk).

Feature flag: `AGORA_FLAG_HUMANHAND=1` (off by default; wording needs legal review).

## Model
- Record per work item (`item_id`: an ipregistry Title id or any work id), optional `group_id`, status draft|sealed.
- Human contributions: category (`conception`, `experimental_design`, `key_decision`, `ai_output_selection`,
  `interpretation`, `writing_editing`, `correction`), who (a human; agents rejected), when, short summary, evidence
  references `{type: ledger|seal|vault|chat|ipregistry|agents_audit|other, ref (id), sha256?}`: ids and hashes
  only, any other key (e.g. message text) is dropped. An entry naming someone else is unconfirmed until that
  person confirms it (`require_human`).
- AI involvement: agent/model name + tasks, `declared` by members or imported from the agents audit log
  (metadata only) via `agents.api.audit_summary(db, group_id) -> [{agent_id, agent_name, actions, count, first_at,
  last_at}]` **if that function exists** (requested on the board; otherwise import returns nothing).
- Sealing: all entries confirmed -> SHA-256 of the canonical record JSON sealed with `seal.api.seal_hash`; a sealed
  record is frozen (start a new record for later work).

## Exports
- Journal AI-use disclosure draft (`agora-ai-use-disclosure/v1`): general description of AI tools and tasks, human
  contributions by category, responsibility sentence; anything unconfirmed or unsealed is marked "(unverified)".
  Follows common ICMJE-style practice (AI not an author, describe use, humans responsible); the authors edit it.
- Inventorship-evidence bundle (`agora-inventorship-evidence/v1`) for a patent attorney: entries by person,
  conception entries, AI involvement, the item's ipregistry Trail, seal proof bundles, list of unverified items.

## Routes (/v1/humanhand)
`GET /categories`; `POST /records` {item_id, title, group_id?} (human); `GET /records` (mine); `GET /records/{id}`
(creator, group members, named contributors); `POST /records/{id}/entries` (human, creator/group member);
`POST /entries/{id}/confirm` (the named person, human); `POST /records/{id}/ai-uses` {agent_or_model, tasks};
`POST /records/{id}/ai-uses/import`; `POST /records/{id}/seal`; `GET /records/{id}/export/journal`;
`GET /records/{id}/export/inventorship` (human; creator, group member or named contributor).

## api.py
`get_record(db, record_id, viewer_id=None)`, `records_for_item(db, item_id)`, `journal_statement(db, record_id)`,
`export_user_data(db, user_id)`, `delete_user_data(db, user_id)`, `STATEMENT`.

## Events
Publishes `humanhand.sealed` {record_id, item_id, seal_id}. Consumes `user.deleted`: draft records and draft
entries are deleted; in sealed records the person's entries are anonymised.

## Not done
No automatic pull from chat (members add message ids/hashes); no signature of exports; no PDF rendering.
