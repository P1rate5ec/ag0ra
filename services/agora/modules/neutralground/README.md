# neutralground: Neutral Ground (control plane)

Spec: "Trust between groups" / Neutral Ground, and locked-ideas round 1 #4. A temporary third server two groups
open together: each loads its secret part, neither can download the other's, nothing leaves unless both sign,
then it is wiped. Cheap first version per the locked entry: standard locked image, two-signature exit, auto-wipe
after at most 30 days, **non-regulated data only**.

This module is the **coordination/control plane** plus a **container provider** for the ground. The ground sits
behind the `GroundProvider` interface (`provider.py`: `provision`, `destroy`). Two providers exist, chosen by
`AGORA_NEUTRALGROUND_PROVIDER`:
- `fake` (default; dev and tests need nothing): in memory, no network.
- `container` (`container.py` + `docker_client.py`): real Docker containers on the Agora host, via the `docker` CLI
  (argument lists, never a shell). Tests use `FakeDockerClient`; `tests/neutralground/test_live_docker.py` runs real
  containers when `AGORA_LIVE_DOCKER=1`.
Both also implement the optional `RunnableGround` extension (`stage`, `run`, `read_output`) used by the run step.

## What the control plane guarantees (built and tested)
- Only a human admin of group A can propose; only a human admin of group B can accept; the opener may not belong to both groups.
- Every route/API call checks membership; outsiders get 404 (no existence leak). Members can load material only for their own group.
- Manifests: each item `{name, sha256}` is sealed with `seal.api.seal_hash` (timestamped, hash-only: content never reaches Agora).
  Views and `session_status` show the other side's material only as a **count**; names and hashes are shown only to their own group. The audit log records counts, not names.
- Export queue: every outbound artifact needs a signature from a human admin of **each** group (2-of-2). On the second
  signature the artifact hash is sealed and `neutralground.export_released` is published. Pending exports are voided at wipe.
- Expiry timer (default and max 30 days); `api.expire_due(db)` wipes overdue sessions (registered in `api.PERIODIC_JOBS`, every 15 minutes, run by `python -m agora.worker`).
  Any state-changing call also checks expiry first.
- Wipe (either group's human admin, or expiry): provider `destroy`, then a **sealed wipe record**
  (`seal_payload`, kind `neutralground.wipe`, JSON with session, groups, provider ref, attested flag, reason, item count, provider evidence).
- Full audit trail per session (`GET /sessions/{id}/audit`, members of either group).

## Run step (added with the container provider)
1. Each group lists items in its manifest (`{name, sha256}`, sealed) as before.
2. `stage_input`: a member uploads an item's bytes; they must hash to that item's sealed sha256 (same name, own group).
   Bytes go to the ground (host dir, mounted read-only at `/in/a` for group A, `/in/b` for group B), never into the DB.
3. `run_job`: a human admin of either group runs a command (argv list). Each output file in `/out` becomes a
   **pending 2-of-2 export request** (`artifact_name = run-<run_id>/<name>`, its sha256). The run returns names,
   hashes and sizes only. Job stdout/stderr are discarded (they could carry the other side's data); only the exit
   status is kept. Audit records the run id, status, output count and the command's sha256.
4. `released_output` / `GET /exports/{id}/content`: bytes of an output, only after admins of **both** groups signed,
   only to members of either group, only while the session is open, and only if the held bytes still match the
   released hash. Wipe destroys held outputs.

### What the container provider enforces per run (verified by the live tests on this host, Docker 29.9, cgroup v1)
- Fresh container `agora-ng-<ref>-<run_id>`, labelled `agora.ng.ref=<ref>`; removed (`rm -f`) after every run.
- `--network none` (only `lo`; TCP connect and DNS fail: tested), `--read-only` root (write to `/etc` gives EROFS: tested),
  inputs bind-mounted `readonly` (write fails: tested), private tmpfs `/work` (writable: tested), `/tmp`, `/out`
  (size-capped; `/tmp` and `/out` noexec), `--cap-drop ALL`, `--security-opt no-new-privileges`, `--ipc none`,
  `--user 65534:65534` (tested), `--cpus`, `--memory` = `--memory-swap` (OOM detected via the cgroup `oom_kill`
  counter: tested), `--pids-limit` (tested), `nofile` and `core=0` ulimits, `--pull never` at run time.
- Wall-clock timeout: the job runs via `docker exec` under PID 1 `sleep`; on timeout the container is force-removed,
  which kills the job (tested with `sleep 300` and a 3 s limit).
- Image: `AGORA_NEUTRALGROUND_IMAGE` (default `python:3.12-alpine`), pinned with `AGORA_NEUTRALGROUND_IMAGE_DIGEST=sha256:...`
  (referenced as `repo@digest`; a wrong pin fails provisioning: tested). The image is pulled only at provision time
  (`AGORA_NEUTRALGROUND_PULL_MISSING`, default on).
- Output collection: `/out` is read as a tar stream from inside the container (no host bind for outputs, so no
  symlink tricks on the host); only regular files leave; absolute or `..` paths abort the collection; file count
  (`MAX_OUTPUT_FILES`, 50) and total size (`OUT_TMPFS_MB`, 50) are capped; files are written host-side with `O_EXCL|O_NOFOLLOW`.
- Destroy: removes every container with the session label and deletes the session directory; evidence counts both.
  Files are unlinked, **not** securely overwritten.
- Settings (`config.py`, prefix `AGORA_NEUTRALGROUND_`): `PROVIDER`, `DOCKER_BIN`, `IMAGE`, `IMAGE_DIGEST`, `PULL_MISSING`,
  `RUN_USER`, `CPUS`, `MEMORY_MB`, `PIDS_LIMIT`, `NOFILE_LIMIT`, `WORK_TMPFS_MB`, `OUT_TMPFS_MB`, `TIMEOUT_S`,
  `MAX_TIMEOUT_S`, `MAX_OUTPUT_FILES`, `MAX_INPUT_MB`, `WORK_DIR` (must be a path the Docker daemon sees, i.e. same host).

### Security assumptions of the container provider
- The Agora host, its root user and the Docker daemon are trusted. Whoever operates Agora **can read staged inputs,
  held outputs and container memory**. The promise is "protected from your partner (and from the code you run
  together) by how Agora set the box up, plus an audit log", not "even Agora can't look".
- Container isolation (shared kernel, default seccomp/AppArmor profile) is the boundary between the job and the host.
  A kernel or runtime escape breaks it. gVisor/Kata (`--runtime`) or a microVM would narrow this; not configured.
- Both groups' material is visible to whatever code runs; the run step trusts that both groups agreed on the command
  (today one admin starts a run; the other side sees the command in `GET /sessions/{id}/runs` and must sign every output).
- Approvers see an output's name, size and hash, not its content, before signing (a preview would itself be a leak).
- Runs are synchronous inside the HTTP request (bounded by the timeout); a job queue is not built.
- Inputs pass through the Agora API process on their way to the ground (same host).

## What still needs a confidential-computing provider ("even Agora can't look"): a human/vendor decision
- Hardware: confidential VMs (AMD SEV-SNP or Intel TDX) so the host cannot read memory; Vultr support unverified;
  IONOS (Frankfurt) and the major clouds offer it. Pick a vendor and account (see `docs/NEEDS_HUMAN.md`).
- Remote attestation verified **before** any upload (measured image + launch digest), with `attested=true` recorded
  in the session and the wipe seal; today `attested` is always `false`.
- Uploads encrypted end to end to a key released only to the attested VM (per-group upload endpoints), so inputs
  never pass through Agora in clear; per-session disk key destroyed at wipe.
- An egress gateway on the ground that refuses any artifact whose hash is not released.
- Physical-access attacks on these chips were shown in 2025, so even then the claim is "partner and remote attackers".

## What depends on a sealed/attested environment that is NOT built
- That neither group can actually read or copy the other's files on the ground, that the only egress is the export
  queue, and that "wiped" really destroyed disks and memory: these are properties of the server image and host,
  which do not exist yet. Today the control plane records hashes, signatures and a provider's destroy evidence; it
  cannot prove what happened on the machine. Without confidential-computing hardware the honest claim is
  "protected from your partner by how Agora set the server up, plus an audit log", not "the host cannot read it".
- A real provider would reuse `workspaces` provisioning (Vultr today) with a locked image (no shell for either group,
  per-group upload endpoints, egress firewall to the export gateway only, disk encryption with a per-session key
  destroyed at wipe) and ideally confidential-computing VMs (AMD SEV-SNP / Intel TDX) with remote attestation
  checked before any upload (`attested` is always `false` with the fake). **Vultr support for confidential computing is
  unverified**; IONOS (Frankfurt) and the major clouds offer it. 2025 research broke such chips with physical access.
- With a remote/attested ground, export bytes should not pass through Agora: the control plane approves a hash and
  a gateway on the ground refuses any artifact whose hash is not released. With the container provider the ground
  is the Agora host, so released run outputs are served by the API (`/exports/{id}/content`) after the hash check.

## Routes (under /v1, all authenticated)
- `POST /neutralground/sessions` {group_a_id, group_b_id, purpose, meta, ttl_days<=30} (human, admin of A)
- `GET /neutralground/sessions` sessions of my groups; `GET /neutralground/sessions/{id}`
- `POST /neutralground/sessions/{id}/accept` (human, admin of B) -> provision -> `open` (or `failed`)
- `POST /neutralground/sessions/{id}/cancel` (admin, while proposed)
- `POST /neutralground/sessions/{id}/manifest` {group_id, items:[{name, sha256}]} (member of group_id)
- `POST /neutralground/sessions/{id}/exports` {artifact_name, sha256, summary} (member of either group)
- `POST /neutralground/exports/{id}/sign` (human admin); `GET /neutralground/exports/{id}`
- `POST /neutralground/sessions/{id}/wipe` (human admin of either group)
- `GET /neutralground/sessions/{id}/audit`
- `POST /neutralground/sessions/{id}/inputs?group_id=&name=` raw body = file bytes (member of group_id; must match the sealed manifest item)
- `POST /neutralground/sessions/{id}/runs` {command: [argv...], summary, timeout_s} (human admin of either group)
- `GET /neutralground/sessions/{id}/runs` (members of either group)
- `GET /neutralground/exports/{id}/content` bytes of a run output, after both signatures (members of either group)

States: `proposed -> open -> wiped`, `proposed -> cancelled`, `proposed -> failed` (provisioning error; can be wiped).

## api.py (raise agora.core.errors HTTP exceptions: 404 outsider, 403 role, 409 state, 400 input)
- `open_session(db, group_a_id, group_b_id, opened_by, purpose, meta) -> dict`
- `accept_session(db, session_id, user_id) -> dict`
- `session_status(db, session_id) -> dict` (no caller check: keys session_id, group_a_id, group_b_id, status, accepted,
  provider, attested, ttl_days, opened_at, expires_at, wiped_at, wipe_reason, wipe_seal_id, manifest_counts, exports)
- `submit_manifest(db, session_id, group_id, user_id, items: list[{"name","sha256"}]) -> dict` (session view incl. `my_manifest`)
- `request_export(db, session_id, requested_by, artifact_name, sha256, summary) -> dict`
- `sign_export(db, export_id, user_id) -> dict` (export dict: export_id, status pending|released|voided, signed_by_groups, seal_id, ...)
- `wipe(db, session_id, user_id) -> dict`; `expire_due(db) -> int`; `export_is_released(db, export_id) -> bool`
- `stage_input(db, session_id, group_id, user_id, name, data: bytes) -> {slot, sha256, size}`
- `run_job(db, session_id, user_id, command: list[str], summary="", timeout_s=None) -> dict` (run_id, status
  succeeded|failed|timeout|oom|error, exit_code, duration_ms, info, outputs [{name, sha256, size, export_id}])
- `list_runs(db, session_id) -> list[dict]`; `released_output(db, export_id, user_id) -> (name, bytes)`

- `sealed_job(inputs: {"a"|"b": {name: bytes}}, command, *, purpose, timeout_s=None) -> dict` (`oneshot.py`, added
  by the ngapps lane): provision, stage read-only, run once, read `/out`, destroy, all in one call; returns
  `{status, exit_code, duration_ms, outputs: {name: bytes}, provider, attested, image, limits, destroyed, evidence}`.
  No session, no DB rows, no 2-of-2: only for modules whose own control plane gates the output before anyone sees
  it (Forgetful Referee, Traveling Analysis, Look Then Pay).

Table `neutralground_runs` (migration `7c1e0a9d2b44`).

## Events
Published: `neutralground.proposed` {session_id, group_a_id, group_b_id}, `neutralground.opened` {session_id, expires_at},
`neutralground.export_released` {session_id, export_id, sha256, seal_id}, `neutralground.wiped` {session_id, seal_id, reason}.
Consumed: none. Notifications go to group admins on proposal and export requests.

## Execution isolation (security lane 7; details in docs/security/EXECUTION_ISOLATION.md)
- `AGORA_NEUTRALGROUND_EXECUTOR=remote`: the API never drives Docker. `remote.py` sends every ground operation as an
  Ed25519-signed envelope (`jobspec.py`) to the execution worker (`python -m agora.modules.neutralground.executor_worker`,
  AGORA_ROLE=executor, holds only the public key). A `run` envelope carries the job spec: approved input hashes,
  code hash, pinned image, output schema + hash, limits, budget (one run), expiry; the worker checks signature,
  expiry window, single use and every hash before running. Keys: `python -m agora.modules.neutralground.jobspec keygen`.
- Production refuses: an image not pinned by digest (`name@sha256:...`), and the container provider with the local
  executor in any process whose AGORA_ROLE is not `executor` (`Settings.problems` and `build_provider`).
- Every run is bound to approved inputs: session runs may see only files whose hashes are in the sealed manifests;
  one-shot jobs exactly their inputs. `output_files` / `max_total_bytes` drop anything else (`output_rejected`).
- One-shot jobs get their own `ngjob*` directory, destroyed in `finally`; `sweep_stale_grounds` (periodic job) and the
  worker at startup delete leftovers of a crashed process. Session grounds keep staged inputs until wipe/expiry.
- Kill switches (tripwire): "execution" refuses `stage_input`, `run_job`, `sealed_job` (503); "exports" refuses
  `sign_export` and `released_output` (503).

## Stubbed / not done
Confidential-computing provider and attestation (above), a remote ground host (the container provider runs on the
Agora host), a two-admin agreement on the command before a run, an async job queue, secure erase, moderation block check is opener vs accepter only.
