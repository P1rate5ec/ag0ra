# integrations

Imports a person's work (papers, repos, reading lists) into Agora for their profile and for matching. Nothing is
fetched before the user explicitly consents (`connect`), and `DELETE` removes the connection and all imported data.

## Sources
| source | account_id | status |
|---|---|---|
| `orcid` | ORCID iD (defaults to `User.orcid`) | MVP; public API `pub.orcid.org/v3.0/{id}/works` (summaries only, no abstracts) |
| `openalex` | OpenAlex author id `A...` or ORCID iD (default `User.orcid`) | MVP; `/works?filter=author.orcid:...`, abstracts rebuilt from the inverted index, topics with field names, co-author keys, citations, referenced works |
| `arxiv` | author name (`au:` search) | Phase 2; Atom feed parsed with defusedxml |
| `semanticscholar` | S2 author id | Phase 2; `/graph/v1/author/{id}/papers` |
| `crossref` | none; `dois` list in the sync body | Phase 2; `/works/{doi}` |
| `github` | username | Phase 2; public non-fork repos. Token placeholder: a `secret` in the sync body is used for that call only |
| `zotero` | Zotero user id | Phase 2; `secret` = user API key, used for that call only, never stored |
| `google_scholar` | profile URL | link only: URL stored, no scraping, nothing imported |

## Routes (under `/v1`)
- `GET /integrations` sources and my connections
- `POST /integrations/{source}/connect` `{consent: true, account_id?}` records consent (400 without it)
- `POST /integrations/{source}/sync` `{secret?, dois?}` -> `{source, count}`; upserts on (user, source, external_id)
- `GET /integrations/works?source=` my works
- `DELETE /integrations/{source}` disconnect and delete imported data
- `GET /integrations/verified` -> `{available, orcid, sources}`: did the member sign in with ORCID
- `POST /integrations/verified-import` `{sources: ["orcid","openalex"]}` (onboarding's optional import): connects and
  syncs with ONLY the ORCID iD from the member's ORCID sign-in (409 without one), returns `{orcid, imported, errors, works}`;
  one source failing keeps the other's works. Connections and works carry `verified` (account = signed-in ORCID iD).
  Connecting a source to a different account deletes that source's works from the old account first.
- Self-service identity claim (NO ORCID sign-in; `require_member_human`; `identity.py`): `GET /integrations/identity/search?q=`
  (OpenAlex author search; only the typed name is sent), `POST /integrations/identity/claim`
  `{consent: true, identity, display_name?}` (identity = pasted ORCID iD, format + ISO 7064 mod 11-2 checksum validated, or an
  OpenAlex author id `A123`), `GET /integrations/identity` (my claim), `DELETE /integrations/identity` (unlink and delete the
  imported works). Works are fetched from OpenAlex only (ORCID's API is never called on this path). All OpenAlex text is
  untrusted: never put it in an LLM system prompt, render it escaped.

### Verified vs unverified (one rule, everywhere)
- A connection and every work synced from it carry `unverified`. It is **false only when the source is `orcid` or `openalex`
  AND the account is the member's signed-in ORCID iD** (`users.orcid`, from the ORCID identity provider). Everything else is
  unverified: self-service claims, hand-typed iDs, Crossref (member-typed DOIs), Semantic Scholar, arXiv by name, Zotero, GitHub.
  The column defaults to true (fails closed). `works_for` merges duplicates by DOI and clears the flag only when one of the
  merged rows is verified; a verified record never takes co-author keys or topics from an unverified duplicate.
- **Use by other modules**: unverified works may feed a member's own matching VECTOR, never co-authors, topics, fields or
  keywords that are shown to other members as fact (see matching/README). `coauthor_keys()` returns every key, verified or not
  (conflict-of-interest checks want the wider set); a module that treats works as a credential must filter `works_for` on
  `unverified` (list of such modules in docs/ASSUMPTIONS.md).
- **Verified ownership wins**: when a member signs in with ORCID X (`user.created`) or verifies X (`verified-import`, or
  `connect` with the signed-in iD), other members' unverified claims of X, and of an OpenAlex page OpenAlex ties to X
  (`linked_orcid`, looked up at sync), are removed with their works, silently. A claim of an iD someone already verified is
  answered exactly like any claim (no 409: that would reveal who is a member) and stays on the claimant's own list, but
  `works_for` leaves it out, so it reaches no other module. Nothing is ever "upgraded": only an account created with ORCID
  sign-in can import verified works.
- One unverified identity (ORCID/OpenAlex) connection per member (409, mapped to `oi.oneAtATime` in the web): checked in
  `service.connect` and enforced by the partial unique index `uq_integrations_one_claim`, so concurrent claims cannot both win.

### Validation and limits
- `connect` validates every account strictly (`ids.py`): `orcid` takes a checksum-valid ORCID iD, `openalex` an ORCID iD or
  `A` + digits, GitHub/Zotero/Semantic Scholar/arXiv their own shapes. The clients refuse anything else before any request
  (an OpenAlex filter treats `|` as OR and `,` as another filter).
- Rate limits (`limits.py`): ONE bucket of 12 calls/min per member shared by author search, claim, `/{source}/sync` and
  `verified-import` (429), on the app's shared limiter (Redis-backed across processes when the app limiter uses Redis, else
  in process; keys are HMACs of the member id), plus a daily cap of 20 syncs per member (table `integrations_sync_quota`,
  UTC day; disconnecting does not reset it; a sync that fails with 502 is rolled back and not counted).
connect/sync/delete are `require_human` (AI agents cannot do them).

## api.py
- `works_for(db, user_id) -> list[dict]` (title, abstract, doi, year, topics, coauthor_keys, cited_by_count, url, source, unverified...);
  de-duplicated by DOI; claims of an identity another member verified are left out
- `coauthor_keys(db, user_id) -> set[str]`
- `resolve_paper(identifier) -> dict | None` DOI / arXiv id / URL -> `{title, abstract, authors, year, doi, arxiv_id, url}` (Crossref, then OpenAlex for the abstract; arXiv API for arXiv ids). None if unknown or the source fails.
- `new_arxiv_papers(query, since=None) -> list[dict]` category (`cs.LG stat.ML`) or keyword query, newer than `since` (datetime); same shape plus `published`. `[]` on failure.
- `verified_orcid(db, user_id) -> str | None`, `import_verified_works(db, user_id, sources=("orcid","openalex")) -> dict`
- `own_author_keys(db, user_id) -> set[str]` the member's own author keys, normalised (lower case, no orcid.org/openalex.org
  prefix): account ids of their orcid/openalex/semanticscholar connections (claims included, with `linked_orcid`) plus the
  signed-in ORCID iD. For telling the member apart from their co-authors, never as proof of identity.
- `openalex_client()` the configured OpenAlex client (fake unless `AGORA_INTEGRATIONS_LIVE=1`)
- `cited_by_users(db, doi) -> list[user_id]` users who authored or cite the DOI (via stored works / referenced works)
- `export_user_data(db, user_id) -> dict`, `delete_user_data(db, user_id)`

## Events
Publishes `integrations.synced` `{user_id, source, count}` and `integrations.removed` `{user_id, source, count}` (disconnect,
removed claim, account change on a source, `source: "*"` when everything is deleted); matching rebuilds the fingerprint on
both. Consumes `user.deleted` `{user_id}` (deletes all data) and `user.created` `{user_id}` (ORCID sign-in: removes other
members' claims of that iD).

## Tables
`integrations_works`, `integrations_connections` (see models.py; works also keep `references` for citation lookups),
`integrations_sync_quota` (syncs per member per UTC day).

## Settings (`settings.py`, env `AGORA_INTEGRATIONS_*`, module-local like neutralground)
- `AGORA_INTEGRATIONS_CONTACT_EMAIL`: real, monitored address; goes in the User-Agent and OpenAlex `mailto`. With `AGORA_INTEGRATIONS_LIVE=1` in
  production and no real address (empty, `.invalid`, `example.*`), `get_client` raises `IntegrationsConfigError` (routes answer 503). No placeholder is
  ever sent; in dev with none configured no contact is sent.
- `AGORA_INTEGRATIONS_OPENALEX_API_KEY`: the operator's free OpenAlex key (secret; sent only to api.openalex.org, never returned or logged).
- OpenAlex auth lives in ONE function, `clients.openalex_auth_params()`. **Verified** (help.openalex.org/api, read via a cached copy): the key is the
  `api_key` query parameter. **Unverified**: `mailto` as a query parameter (older docs; that page did not mention it). Confirm both before launch.

## Clients / stubs
`clients.py`, `clients_more.py`: httpx clients with injectable `transport`. By default (no env) `get_client` returns an
empty `FakeClient`, so dev and tests never touch the network; set `AGORA_INTEGRATIONS_LIVE=1` for real clients.
Tests use `clients_more.set_client(source, FakeClient(...))` or `httpx.MockTransport`.
**Unverified**: all endpoint shapes were written from memory of the public docs; no live call was made. Check ORCID
`work-summary` fields, OpenAlex `topics.field`, arXiv rate limit (1 request per 3 s), Semantic Scholar key, Zotero headers.
Not implemented: GitHub OAuth flow, ORCID OAuth (sign-in is Keycloak), background periodic sync.
