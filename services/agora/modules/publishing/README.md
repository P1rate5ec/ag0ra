# publishing: write, post, review and (flagged) overlay journals

Spec: "Publishing bridge" and the Risks row on predatory journals. **No real deposit is ever made by default.**
Zenodo, ORCID and Crossref sit behind client interfaces (`clients.py`) with in-memory fakes as defaults. Real adapters
(`HttpZenodo`, `HttpOrcid`, `CrossrefDoi`) take an injectable `httpx` transport and are only built when
`AGORA_PUBLISHING_REAL=1` plus tokens are set; Zenodo defaults to `https://sandbox.zenodo.org/api`, Crossref to
`https://test.crossref.org/servlet/deposit`. Tests never use them over the network.

## What is real now
- **Contract tests** (`tests/publishing/test_clients_contract.py`): each adapter is exercised through `httpx.MockTransport`
  with request/response fixtures from the public docs (Zenodo deposit REST API incl. sandbox base URL; ORCID Member API
  v3.0 work and peer-review JSON with `Location` put-code; Crossref multipart `doMDUpload`). They pin path, method,
  headers, body, parsing and typed `ClientError`s (no secrets in messages). **UNVERIFIED LIVE**: no Zenodo/ORCID/Crossref
  account has been used; the fixtures are our reading of the docs, not recorded live traffic.
- **Crossref XML** is validated against the official Crossref 5.3.1 XSD (`tests/publishing/xsd/`, fetched from
  gitlab.com/crossref/schema; crossref.org itself and w3.org were blocked). JATS and MathML are replaced by two local
  stub schemas (`stub-*.xsd`), so `jats:abstract`/`mml:math` content is not validated. The XSD run found and fixed a real
  bug (`review_date` must not carry `media_type`). Crossref's own servers have not validated a deposit.
- **Local integrity screening** (`integrity*.py`, no outside service): text overlap of the latest version against the
  latest version of every earlier manuscript in Agora (5-word shingles, 128-permutation MinHash, containment estimate,
  flag at 25%); duplicate figures (upload at `POST /manuscripts/{id}/figures`, 64-bit DCT perceptual hash via Pillow, only
  hashes stored, flag at Hamming distance <= 6, within the manuscript and across manuscripts); reference checks (DOI
  syntax, duplicate references, self-citation ratio by author surname and own works, flag above 30% with >= 5 refs; DOIs
  are never resolved). `GET /manuscripts/{id}/integrity` returns the report for group members; journal submission
  selection stores it in `PubSubmission.integrity` (`external` still reports `not_configured` for Crossref Similarity
  Check and paper-mill screening). Limits: only manuscripts inside Agora are compared (not the web), heavy image edits
  evade the hash, surname matching over- and under-counts self-citation. Output is advice for a human editor.

Posting a preprint is open publication, not a patent, not legal advice, not a peer-review guarantee.

## Flow
1. Manuscript (group-owned): title, abstract, format `markdown|latex`, keywords, license, funding, references; versions
   with SHA-256 each. Status: `draft -> ready -> preprint_posted -> under_review -> reviewed -> accepted`.
2. Authors: `authors/sync` takes author list + CRediT roles from `ledger.api.credit_statement` (fallback: manual list).
   Every author must `authors/confirm` (human only) before any deposit; the same call can grant ORCID push consent.
3. `preprint`: target `zenodo` (create deposition, upload, metadata, publish -> DOI) or `arxiv|biorxiv|medrxiv`
   (a prepared package and checklist; the author submits there, then reports the identifier at `deposits/{id}/confirm`).
   Seals the version (`seal.api.seal_hash`), pushes to consenting authors' ORCID (fake client), posts to the feed,
   publishes `publishing.preprint_posted`.
4. Open review: `reviewers/suggest` (matching, other-field flag, COI exclusions with reasons), `invitations`
   (invite, accept/decline with optional anonymity, due dates, `review.send_reminders`), structured review
   (summary, strengths, weaknesses, comments, recommendation `accept|minor|major|reject`), own DOI (DOI client), seal,
   optional ORCID reviewer credit, author responses, `close-round`, `revision` (new version, round + 1, reviewers
   re-invited). COI = author, authors' group member, connection (`requests.api.connections_of`), shared
   `integrations.api.coauthor_keys`, or blocked; reasons are stored in `publishing_coi_log` (own transaction).
   Anonymous reviewer ids are never returned to anyone but the reviewer (reviews, invitations, badges, export, events,
   notifications). The inviting author naturally knows whom they invited.
5. Badges (`badges`): `peer_reviewed`, `replicated` (`missingpiece.api.badges_for("paper", manuscript_id)`),
   `open_data`/`open_code` (must be backed by a public, openly licensed `ipregistry` record owned by an author).
   Evidence JSON is hashed and sealed.
6. Overlay journals (flag `AGORA_FLAG_JOURNALS=1`, **off by default**, 404 otherwise): journal with name, field, ISSN
   placeholder `0000-0000`, COPE-style policies, board with roles; activation refused until an editor in chief, 3 board
   members, written policies and an ISSN exist. Editors select reviewed preprints, decide with required reasoning, a
   conflicted editor must recuse (403, logged); authors consent; the editor in chief publishes -> journal DOI through
   a Crossref deposit client. Local integrity screening runs at selection (see "What is real now"); external similarity and
   paper-mill/AI screening stay interface-only (`IntegrityScreen`, reported as `not_configured`).

## Routes (under /v1/publishing)
`POST/GET /manuscripts`, `GET/PATCH /manuscripts/{id}`, `POST .../versions`, `.../authors/sync`, `.../authors/confirm`,
`.../ready`, `.../preprint`, `.../deposits/{dep}/confirm`, `GET .../reviewers/suggest`, `POST/GET .../invitations`,
`GET .../reviews`, `.../close-round`, `.../revision`, `GET .../badges`, `POST .../badges/open`;
`GET /invitations/mine`, `POST /invitations/{id}/respond`, `.../review`, `GET .../manuscript` (review copy);
`POST /reviews/{id}/responses`; flagged: `POST /journals`, `GET /journals/{id}`, `.../board`, `.../activate`,
`.../submissions`, `.../submissions/{sid}/decision|consent|publish`; `POST .../figures` (multipart image), `GET .../integrity`.

## api.py
- `manuscript_status(db, manuscript_id) -> dict` ({} if unknown)
- `export_user_data(db, user_id) -> dict`
- `manuscript_facts(db, manuscript_id) -> dict`
- `create_manuscript_shell(db, user_id, title, *, group_id, authors, source_kind, source_id, abstract="") -> dict | None`:
  draft in `group_id` (caller must be a member; `ledger_subject_id = source_id`); group members in `authors` become author
  rows, others are listed in the first version. Returns `{id, group_id, authors_added, authors_pending}`, None without a group. Used by Many Hands.

## Events
Published: `publishing.preprint_posted` {manuscript_id, doi, group_id}, `publishing.review_submitted` {manuscript_id,
review_id, doi, group_id} (no reviewer id), `publishing.journal_decision`, `publishing.article_published`. Consumed: none.

## Still needs a human / unverified live
Real Zenodo/ORCID/Crossref calls (sandbox accounts, Crossref membership + DOI prefix, journal ISSN), ORCID member
credentials and `review-group-id`, per-user ORCID OAuth tokens, web-wide similarity and paper-mill screening, scheduler
for `send_reminders`. See `docs/NEEDS_HUMAN.md`.
