# signedskills

Agent skills written or approved by a verified expert, signed with Ed25519, countersigned by Agora after passing tests
in a locked room, and installable only after signature verification. A signature is not a safety guarantee.

- Package: name, version, description, instructions, optional tool manifest, test cases (`{name, input, expect:{contains, not_contains, regex, max_chars}}`).
  Stored with SHA-256 over canonical JSON (sorted keys, compact). Any change is a new version needing new signatures.
- Signed message: `b"agora-skill-v1:" + sha256_hex`. Private keys stay client-side; `PUT /keys/me` registers the public key (base64 raw 32 bytes).
- Verified expert = `integrations.api.works_for` non-empty or `profile.api.persona_for` badges (lazy, degrade to "not verified").
- Locked room: `runner.SkillRunner` interface; default `LLMSkillRunner` uses `agents.api.ask_llm` with no tools/network, skill text only in messages. `FakeSkillRunner` for tests (`runner.set_runner`).
- Publish rule: author signature + all tests pass + scan clean => Agora countersignature (key: `AGORA_SKILL_SIGNING_KEY` base64 32-byte seed; ephemeral per process if unset) => status `published`; `passport.api.record_test` is called when a skill is installed on an agent.
- Scan: prompt-injection / escalation / exfiltration patterns (high = blocks publication); scope/permission keys in the tool manifest are reported as `requested_scopes` but never granted.
- Install (group admin, or own personal agent) re-verifies hash, author + Agora signatures, test pass, scan and revocation. Installs return `granted_scopes: []`.

Routes (`/v1/signedskills`): `PUT|GET /keys/me`, `GET /agora-key`, `POST /skills` (new skill, or new version with `skill_id`), `GET /skills?q=`, `GET /skills/mine`,
`GET /versions/{id}` (signers, tests, installs, verification), `POST /versions/{id}/sign|test|endorse|revoke|install`, `DELETE /installs/{id}`, `GET /installs?target_kind&target_id`, `GET /revocations`.

`api.py`: `installed_skills(db, target_kind, target_id) -> list[dict]` (instructions are untrusted configuration; `allowed_tools`/`granted_scopes` always empty),
`verify_version(db, version_id) -> dict`, `export_user_data`, `delete_user_data` (revokes authored versions, drops key/endorsements).
Events published: `signedskills.published`, `signedskills.revoked`. Consumed: `user.deleted`.
Stubbed: no signed revocation list (plain list endpoint).
