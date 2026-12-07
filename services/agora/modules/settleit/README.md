# settleit: Settle It (a public argument becomes one agreed test run by a neutral lab)

Two humans in a disagreement each state a claim, what result would change their mind, and a prediction. They negotiate one test,
both sign it, it is sealed (`seal.api.seal_hash`, kind `settleit_test`) before anything runs, then a conflict-checked neutral lab runs it and
submits a sealed result. The page shows the agreed test, the pre-registered predictions and the result; **no winner is declared beyond the
pre-agreed criteria**. No betting, no public scoreboards, no rankings. Not legal advice and not arbitration.

## Flow and routes (`/v1/settleit`)
- `POST /disputes` {other_user_id, topic, source_kind: feed_thread|group|none, source_ref} (human; for `group`, both must be members) -> invitation.
- `POST /disputes/{id}/respond` {accept} (the invited party). `PUT /disputes/{id}/claim` {claim, would_change_mind, prediction}: editable until anyone signs the current test version.
- `POST /disputes/{id}/tests` {protocol, success_criteria: {outcome_key: description (>=2)}, inconclusive_criteria}: new version, resets signatures.
  An `inconclusive` outcome is always added. `POST /disputes/{id}/sign` {version}: when both signed, the payload (test + both claims) is sealed and frozen.
- `GET /disputes/{id}/lab-candidates` (parties): `matching.api.search_people` filtered by the conflict check.
- `POST /disputes/{id}/lab` {lab_user_id, amount_minor?, currency}, `/lab/approve`, `/lab/reject` (parties); `POST /lab/answer` {accept} (the lab). Both parties must approve the lab
  before it is asked; the lab sees nothing until then. Conflict check (`api.conflict_reasons`): blocks, `requests.api.are_connected`, shared groups,
  shared `integrations.api.coauthor_keys` with either party. Any hit = 409 with the reasons.
- Optional payment: if `amount_minor` is given, on lab acceptance `escrow.api.create_deal` makes a **draft** deal (buyer = who proposed the lab, one `both_sign_off` milestone).
  Sandbox only; Agora holds no funds; failure is recorded in `escrow_note` and does not block the test.
- `POST /disputes/{id}/result` {outcome (one of the pre-agreed keys), observations, data_sha256} (the lab only): sealed (kind `settleit_result`).
- `POST /disputes/{id}/responses` {text <= 1000}: one short response per party after the result.
- `GET /disputes`, `GET /disputes/{id}` (page included): parties, and the lab once asked; everyone else gets 404.
- Public page (flag `AGORA_FLAG_SETTLEIT_PUBLISH=1`, default OFF, needs legal review: it names people in a public disagreement):
  `PUT /disputes/{id}/publish` {publish} per party; `GET /public/{id}` only when the flag is on, the dispute has a result and both consented. Pen names (`profile.api.persona_for`) or "Party A/B" only.

## api.py
`conflict_reasons(db, candidate_id, party_a, party_b) -> list[str]`, `dispute_summary(db, dispute_id) -> dict | None`, `export_user_data(db, user_id)`, `delete_user_data(db, user_id)`.

## Events
Publishes `settleit.created|sealed|resulted`. Consumes `user.deleted` (claims and responses blanked, open disputes cancelled, ids pseudonymised, seals kept).

## Stubbed
No UI; no feed-thread link validation (the ref is stored as text); escrow release is the normal escrow flow; hand-run template process is out of band.
