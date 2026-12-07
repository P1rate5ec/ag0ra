# nearmiss

Teams privately share agent failures as tests others can run. Source hidden; results are pass/fail counts only.

- Filing (`POST /reports`, human, group member): what the agent was asked, what it did wrong, why it mattered, severity (low|medium|high|critical),
  environment/tool, a **required redaction checklist** (`GET /config` lists the keys; all must be `true`), and a test: scenario `prompt`
  (defaults to the scrubbed "asked") plus a property that must hold (`must_contain`, `must_not_contain`, `regex_absent`, `description`).
  Every text field is auto-scrubbed (`scrub.py`: emails, URLs, API-key-like strings, IPs, phones, home paths); only scrubbed text is stored and
  the response shows the redaction counts. Use fake values in scenarios: real secrets are scrubbed and the test may stop meaning anything.
- Common test schema `agora.nearmiss.test/v1`: `{schema, prompt, property, severity, environment}`.
- Audience at filing: `{"kind":"group","group_id"}`, `{"kind":"circle","circle_id"}` (a named circle your group owns, `POST /circles`), or `{"kind":"all_verified"}`
  (groups with a member who has works or verified badges; any open group if those modules are missing or `AGORA_NEARMISS_REQUIRE_VERIFIED` is not 1).
- Anonymity: a pool (audience key) releases its tests only when at least K distinct teams contributed to it (`AGORA_NEARMISS_MIN_TEAMS`, default 3). Browse output never carries source ids.
- Give-to-get: a team must have contributed at least `AGORA_NEARMISS_MIN_CONTRIBUTIONS` (default 1; 0 turns it off) near-misses to browse or report results.
- Running: `api.run_test(db, user_id, group_id, test_id, runner)` with any runner exposing `answer(question) -> str` (houseexam `ModelRunner` is compatible; `FakeRunner` provided),
  or report `POST /tests/{id}/results {group_id, passed}` after running locally. Only the pass/fail per team per test is stored.
- Contributors see `other_teams_ran` and `other_teams_also_fail` in `GET /reports/mine`; hidden (null) until at least K other teams have run it.

Routes (`/v1/nearmiss`): `GET /config`, `POST|GET /circles`, `POST /reports`, `GET /reports/mine?group_id`, `DELETE /reports/{id}`, `GET /pools?group_id`,
`GET /tests?group_id`, `GET /tests/{id}?group_id`, `POST /tests/{id}/results`.
`api.py`: `run_test`, `evaluate`, `FakeRunner`, `export_user_data`, `delete_user_data`. Consumes `user.deleted`. Publishes no events.
Stubbed: no curated public-incident seed set; the scrub is pattern-based and cannot catch names or free-text secrets.
