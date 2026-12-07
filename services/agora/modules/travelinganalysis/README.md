# travelinganalysis: Traveling Analysis (control plane)

Spec: "Trust between groups" / Traveling Analysis; locked-ideas round 1 #2. Instead of asking for someone's data,
you send your analysis, sealed and timestamped. It runs on the data owner's server with the internet off, and only
a small results table comes back after they approve it. Cheap first version per the locked entry:
**non-regulated data only**, both sides in workspaces, one template ("run my scoring script on your held-out data").

## Flow
1. Requester (human, not a member of the owner group) submits a package: `code_sha256` of the code archive +
   manifest `{language: python|r|julia, entrypoint (relative path), allow_free_text: bool,
   output_schema: {columns: [{name, type: int|float|count|category|bool|text}], max_rows<=10000,
   max_columns<=50, max_bytes<=1000000}}` + `data_ref` (which owner dataset). The hash is sealed with
   `seal.api.seal_hash` (kind `travelinganalysis.package`, manifest in meta): timestamped evidence of what was sent.
   `text` columns are refused unless `allow_free_text` is declared (and the owner sees that when reviewing).
2. A human admin of the data-owner group reviews and approves or rejects; it may raise the small-cell
   minimum (`min_count`, default 10, never below `AGORA_TA_MIN_COUNT_FLOOR`, default 5).
3. The requester uploads the code archive (`POST /packages/{id}/archive`, tar.gz, must hash to the sealed
   `code_sha256`). The owner admin triggers the run. The `Runner` (`runner.py`) returns a table: `FakeRunner`
   (scripted) or `ContainerRunner` (real, below).
4. The control plane enforces: exact declared columns in order, cell types, category strings <= 64 chars and
   single-line, row cap, byte cap (canonical JSON), then **small-cell suppression**: in any row with a `count`
   cell `0 < n < min_count`, that count and every int/float cell in the row are nulled (`suppressed_cells`).
   Any violation blocks the whole result (no partial release, rows discarded); the owner can fix and re-run.
5. A human owner admin approves the exact table, or rejects it. On release the canonical table is sealed
   (`seal_payload`, kind `travelinganalysis.result`), its sha256 recorded, and the requester notified.
6. Full audit trail (`GET /packages/{id}/audit`; the requester does not see violation details).

## What the control plane guarantees (built and tested)
Membership/role checks everywhere (outsiders 404; only owner admins approve/run/release; humans only);
the requester never sees rows before the owner releases them; schema, size caps, small-cell suppression and the
free-text rule are enforced server-side on whatever the runner returns; package and released result are sealed;
audit trail.

## The container runner (phase 1C, real)
`AGORA_TA_RUNNER=container` (or auto when `AGORA_NEUTRALGROUND_PROVIDER=container`). Stand-in for the data owner's
machine: the same Docker host, a separate locked container per run.
- Archive: stored outside the DB (`AGORA_TA_PACKAGE_DIR`); its sha256 is checked on upload and again before every run.
- Data: `AGORA_TA_DATA_DIR/<owner_group_id>/<data_ref>/` (placed by the owner/operator; scoped per group so a package
  cannot name another group's data; regular files only, count/size capped).
- Run: `neutralground.api.sealed_job` with the archive at `/in/a/package.tar.gz` and the data at `/in/b` (both
  read-only), `--network none`, read-only root, non-root, cap-drop ALL, CPU/memory/pids limits, wall-clock timeout
  (`AGORA_TA_TIMEOUT_S`, default 1800). `ground_job.py` unpacks the archive into tmpfs (refusing absolute paths, `..`,
  links and devices), runs `python -I <entrypoint> /in/b`, takes its **stdout** (a JSON object
  `{"columns": [...], "rows": [[...]]}`, capped) as the result, discards stderr, and writes only `/out/result.json`.
  The ground is destroyed after the run. Evidence recorded on the result: image, limits, exit status, duration,
  verified code hash, data file count and digest (never data).
- The table then goes through the unchanged enforcement and the owner's release step. Verified with real Docker
  (`tests/travelinganalysis/test_container_runner.py`, `AGORA_LIVE_DOCKER=1`, including no network and read-only data).
- Python packages only (python:3.12-alpine, standard library only; no pip at run time). R/Julia need another image.

## What is still not real (needs a human or later work)
- The "owner's machine" is the Agora host: the Agora operator can read the data and the archive. A real deployment
  puts the runner in the owner's own workspace with an agent that fetches approved jobs and posts tables back
  (`infra/trust-runner/` is the shell reference); not built. Data is copied into the ground (staged), not mounted
  in place, and is capped at 200 MB.
- Small-cell suppression and schema checks reduce, not eliminate, disclosure risk: a malicious script can encode
  information in the allowed numbers. The owner's human review of the code and of the exact table is the real control.
- Regulated human data (health records) must stay on the institution's own machine and needs ethics/legal review
  (see docs/NEEDS_HUMAN.md). Not supported in this version. No confidential computing / attestation.

## Routes (under /v1)
- `POST /travelinganalysis/packages` {owner_group_id, title, description, data_ref, code_sha256, manifest} (human)
- `GET /travelinganalysis/packages`, `GET /travelinganalysis/packages/{id}`
- `POST /travelinganalysis/packages/{id}/review` {approve, note, min_count} (owner admin, human)
- `POST /travelinganalysis/packages/{id}/archive` raw body = tar.gz matching `code_sha256` (requester, human)
- `POST /travelinganalysis/packages/{id}/run` (owner admin, human)
- `POST /travelinganalysis/results/{id}/decide` {release} (owner admin, human)
- `GET /travelinganalysis/results/{id}` (rows for owner members, or for the requester once released)
- `GET /travelinganalysis/packages/{id}/audit`

## api.py
- `submit_package(db, requester_id, owner_group_id, title, code_sha256, manifest, data_ref="", description="") -> dict`
- `package_status(db, package_id) -> dict` (requester view, no unreleased rows)
- `released_result(db, package_id) -> dict | None` ({columns, rows, sha256, seal_id})
- `validate_manifest(manifest) -> (normalised, problems)`

## Events
Published: `travelinganalysis.submitted` {package_id, owner_group_id}, `travelinganalysis.released`
{package_id, result_id, seal_id}. Consumed: none.

## Stubbed
Job pickup agent on the owner's own workspace (the container runner runs on the Agora host), R/Julia images.
