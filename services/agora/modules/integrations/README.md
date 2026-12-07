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
connect/sync/delete are `require_human` (AI agents cannot do them).

## api.py
- `works_for(db, user_id) -> list[dict]` (title, abstract, doi, year, topics, coauthor_keys, cited_by_count, url, source...); de-duplicated by DOI
- `coauthor_keys(db, user_id) -> set[str]`
- `resolve_paper(identifier) -> dict | None` DOI / arXiv id / URL -> `{title, abstract, authors, year, doi, arxiv_id, url}` (Crossref, then OpenAlex for the abstract; arXiv API for arXiv ids). None if unknown or the source fails.
- `new_arxiv_papers(query, since=None) -> list[dict]` category (`cs.LG stat.ML`) or keyword query, newer than `since` (datetime); same shape plus `published`. `[]` on failure.
- `cited_by_users(db, doi) -> list[user_id]` users who authored or cite the DOI (via stored works / referenced works)
- `export_user_data(db, user_id) -> dict`, `delete_user_data(db, user_id)`

## Events
Publishes `integrations.synced` `{user_id, source, count}`. Consumes `user.deleted` `{user_id}` (deletes all data).

## Tables
`integrations_works`, `integrations_connections` (see models.py; works also keep `references` for citation lookups).

## Clients / stubs
`clients.py`, `clients_more.py`: httpx clients with injectable `transport`. By default (no env) `get_client` returns an
empty `FakeClient`, so dev and tests never touch the network; set `AGORA_INTEGRATIONS_LIVE=1` for real clients.
Tests use `clients_more.set_client(source, FakeClient(...))` or `httpx.MockTransport`.
**Unverified**: all endpoint shapes were written from memory of the public docs; no live call was made. Check ORCID
`work-summary` fields, OpenAlex `topics.field`, arXiv rate limit (1 request per 3 s), Semantic Scholar key, Zotero headers.
Not implemented: GitHub OAuth flow, ORCID OAuth (sign-in is Keycloak), background periodic sync, rate limiting.
