# workspaces: group workspaces (private cloud sandboxes)

Any group can rent its own private VPS in a country it picks. **The group owns the server and the keys; Agora
only sets it up and handles billing.** Nothing real is provisioned by default: the provider is an interface
and the default is an in-memory fake. Vultr is never called unless a human sets a real key **and**
`AGORA_WORKSPACES_ENABLE_REAL_PROVIDER=1`.

## Files
- `providers.py`: the `VpsProvider` interface (`find_by_label` for idempotent creation; list regions, list plans with `monthly_price_minor`, create
  instance from cloud-init user-data, get status, snapshot, halt, resume, destroy, list/delete snapshots),
  `FakeVpsProvider` (default), `ManualProvider` (FlokiNET-style: each action becomes an `OperatorTask` for a
  human operator), `get_provider(name, db)` and `set_provider()` for tests.
- `vultr.py`: `VultrProvider` for Vultr API v2 (httpx, injectable transport). Paths and fields checked against
  Vultr's official Go client (govultr) on 2026-12-05; **never run against the live API** (no account may be used).
  Contract tests `tests/workspaces/test_vultr_contract.py` with hand-recorded fixtures (`tests/workspaces/fixtures/vultr/`)
  pin paths, bodies, cursor paging, dollar->cent conversion, state mapping, errors (status kept, no key or body in
  messages), 429 retry (any method) and 5xx retry (GET only; a create is never blindly repeated). UNVERIFIED LIVE.
- `s3.py`: minimal S3-compatible client (SigV4 over httpx, path-style; buckets, objects, ListObjectsV2 paging,
  presigned GET/PUT). `storage.py`: workspace storage on top of it. `storage_routes.py`: member routes (flag).
- `headscale.py`: `HeadscaleProvider`, the mesh client for a self-hosted Headscale (**verified live**, see below).
- `lifecycle.py`: state machine, audit trail, billing, `tick(db, now)`.
- `service.py`: create, keys, upload rules (by vote), fair-share split, Shamir policy, export, end/wipe.
- `templates.py`: renders `infra/workspace-templates/` into cloud-init YAML (no secrets in the output).
- `keys.py`: X25519 public key parsing (base64 or `age1...`), bech32 age encoding, fingerprints.
- `shamir.py`: GF(256) Shamir split/combine reference implementation (intended to run client-side).

## Tool bundles (`installs.py`, `infra/workspace-installs/`)

Create requests (`POST /groups/{id}` and `POST /groups/{id}/own-server`) take optional `fields`, `bundles`
(catalogue ids or `recommended`), `tools` (optional tools of the chosen bundles), `with_optional` and `tiers`
(default `["open"]`), validated against `infra/workspace-installs/catalog.json` (loaded once; override with
`AGORA_WORKSPACE_INSTALLS_DIR` or `AGORA_WORKSPACE_INSTALLS_CATALOG`) and stored in `Workspace.installs`.

- Cloud-init writes `agora-install`, `lib/methods.sh`, `lib/licence.sh` (gz+b64, ~17 KB), `agora-install-bootstrap`,
  `/etc/agora/installs.json` (data only) and the group's `fields` in `/etc/agora/workspace.json`. When bundles were
  picked, the last runcmd starts `agora-install-bootstrap` with `systemd-run` (the workspace comes up first).
- The catalogue (~760 KB, ~146 KB gzipped) is too big for user-data, so the bootstrap downloads it from
  `{AGORA_PUBLIC_URL or public_base_url}/v1/workspaces/installs/catalog.json` (HTTPS; plain HTTP only for
  localhost) and refuses it unless its SHA-256 matches the pin in `installs.json`. Then `agora-install apply --yes
  [--tiers ...] [--with-optional] <bundles> <tools>`. A catalogue changed between creation and boot installs nothing
  (the admin re-runs by hand). Rendered user-data with bundles is ~34 KB.
- Own servers: the script writes the same files as readable heredocs, marks `/etc/agora/own-server.json`
  (`"wall_e": "offered"`: agora-install offers wall-e but leaves it off) and runs the bootstrap last, in the
  foreground. Rented workspaces get wall-e on by default (agora-install's own default for `workspace.json`).
- The API image gets `infra/` through a named build context (see `services/Dockerfile`).

## Lifecycle
`requested -> awaiting_funds -> provisioning -> active -> low_balance -> grace -> paused -> (resumed) active`;
any live state `-> ended` (wipe). `failed` if the provider refuses to create (the paid period is kept and reused
on retry). Every change is a `WorkspaceEvent` row (append-only audit trail) and publishes
`workspaces.state_changed`.

`tick(db, now)` (run hourly by a scheduler; also `POST /v1/workspaces/admin/tick` for staff):
- requested/awaiting_funds: charge the first 30-day period from the group wallet, then create the server.
  **Exactly one server per workspace (audit H3):** the charge and the `provisioning` state (no `instance_id` yet,
  label `agora-ws-<workspace id>`) commit first; only then is the provider called (`ensure_instance`, from the
  side-effect outbox `workspaces.create_instance` right after the route's commit, or from the next tick), under a
  row lock (Postgres `FOR UPDATE`), and it first asks `provider.find_by_label(label)` and adopts a server it
  already rented. A failed lookup never creates blind. The tick commits per workspace with a savepoint per
  workspace (`jobs.each_item`), so a database error in one workspace cannot roll back another's `instance_id`.
  `wipe` also finds an unrecorded server by its label. Because the server is rented after commit, the create route
  answers `provisioning`; a provider refusal shows as `failed` on the next read.
- provisioning: poll the provider; when running, go `active` and post the URL into the group chat (once).
- active: 7 days before renewal with too little in the wallet, one `low_balance` reminder per period.
- due date: charge the next period (idempotency key `workspace:<id>:period:<n>` plus a unique
  `(workspace_id, period)` row, so re-running tick never double-charges). Unpaid -> `grace`
  (`grace_days`, default 14, configurable 1..60) with notifications.
- grace expired: **snapshot first, then halt** -> `paused`. Never deleted.
- paused: once the wallet covers a month, charge and resume (or an admin calls `/resume`).
- ended: only after explicit confirmation (passed governance vote, or admin typing the group's exact name when
  governance is not installed). Destroys the instance and **all** snapshots.

## Keys held by the group (what Agora can and cannot see)
- Admins register X25519 public keys (`age` recipients). Agora stores only the public key and a fingerprint.
- Cloud-init runs `agora-setup` on the server at first boot: it generates the LUKS passphrase and every app
  admin password **on the server**, formats the encrypted data volume, and encrypts a recovery bundle to the
  admins' keys with `age`. Admins download `https://<host>/.well-known/agora-keys/bundle.age` and decrypt it on
  their own device. Plaintext never goes to Agora or the provider API.
- After a reboot or resume, an admin unlocks with `agora-unlock` (the passphrase is not stored on disk).
- Optional Shamir k-of-n split of the recovery secret among members: Agora stores only the policy `{k, n}`;
  the split runs client-side (`shamir.py` is the tested reference for the web/mobile ports).

**Agora can see:** billing and wallet data, plan/region/template, the server's hostname and IP, the admins'
public keys and fingerprints, the upload-rule choice, the audit trail, export requests.
**Agora cannot see:** files, notebooks, code, passwords, the disk passphrase, or the decrypted bundle.
**Honest limits:** the user-data (cloud-init) passes through Agora and the provider, so it must and does contain
no secret. While the server runs, the unlocked key is in its RAM; a hosting provider with host access could in
principle read memory (confidential-computing servers would close this; Vultr support is unconfirmed, see the
spec's Hardware note). Providers act on abuse reports and legal orders regardless of what we promise. Agora
could also, in theory, ship a malicious template to *future* workspaces; templates are open in this repo.
The promise shown to users ("We can't read it, we don't scan it, and we only act on a server when the law or
the hosting provider requires it.") needs **lawyer review before launch** (logged in `docs/NEEDS_HUMAN.md`).

## Upload rules
`none` or any of `malware_scan` (ClamAV), `strip_metadata` (mat2), `redact_personal_data` (best-effort regex
for e-mails and phone numbers in text files; not anonymisation). Rules are rendered into
`/etc/agora/upload-rules.json` on the server and run there by `agora-upload-hook`. **Agora scans nothing.**
Changes go through `governance.api.propose(..., "workspaces.set_upload_rules", ...)`; when governance is not
installed, group admins change them directly. After a change, an admin applies the file shown by
`GET .../upload-rules/config` with `sudo agora-set-rules` (Agora has no access to the server).

## Routes (prefix `/v1/workspaces`; membership checked on every route)
| Method | Path | Who |
|---|---|---|
| GET | `/catalog?provider=fake\|vultr\|manual` | any user: regions, plans (minor units), templates, rules, `purchase`; `&installs=true` adds the tool-bundle catalogue |
| GET | `/installs/catalog.json` | public, no auth: agora-install's catalogue byte for byte (`X-Catalog-SHA256`); new workspaces download it at boot |
| POST | `/groups/{group_id}` | group admin, human only, **web only** (`X-Agora-Client: ios/android/mobile` -> 403) |
| GET | `/groups/{group_id}` | member: `{"workspace": dict \| null, "purchase": {...}}` |
| GET | `/{id}`, `/{id}/events` | member |
| PUT | `/{id}/keys/me` | group admin, human |
| PUT | `/{id}/upload-rules` | member proposes (vote); admins only when governance is missing |
| GET | `/{id}/upload-rules/config` | member |
| PUT | `/{id}/billing-split` | group admin: `equal` \| `one_payer` \| `custom` weights |
| GET | `/{id}/shares` | member: suggested monthly share per member (sums exactly to the price) |
| PUT | `/{id}/shamir` | group admin: `{k, n}` policy |
| POST | `/{id}/export` | member: export request (admins notified; `agora-export` runs on the server) |
| POST | `/{id}/resume`, `/{id}/retry` (after `failed`) | group admin, human |
| POST | `/{id}/end`, `/{id}/end/confirm` | group admin, human |
| GET/POST | `/admin/operator-tasks`, `/admin/operator-tasks/{task_id}/complete`, `/admin/tick` | Agora staff |

Every workspace response carries `purchase: {"channel": "web", "in_app_purchase": false}`: the mobile app only
uses workspaces.

## Workspace storage (`s3.py`, `storage.py`, `storage_routes.py`)
One S3 bucket per workspace (`agora-ws-<id>`) on any S3-compatible server. `WorkspaceStorage` enforces object-key
rules (no absolute paths, `..`, empty segments or control characters), a per-workspace quota (default 1024 MB;
overwrites are counted once) and a proxied-put size limit (default 50 MB), and issues presigned URLs. Presigned PUTs
sign `content-length`, so the storage server refuses any other size (verified on MinIO). Quota is enforced by Agora
(S3 has none); two presigned uploads issued at the same moment can overshoot by one object each. When a workspace
reaches `ended`, `handlers.py` deletes every object and the bucket.

**Who can read it:** whoever holds the S3 credentials. With the setup here Agora's backend holds them, so unlike the
encrypted data volume, **Agora can read this storage**. Features that use it must say so or encrypt first (House Exam
encrypts each item with AES-256-GCM before upload). Target design: MinIO on the group's own server, reachable over the
mesh, with per-workspace credentials; not built (one endpoint per deployment from env for now).
Env: `AGORA_WORKSPACE_S3_ENDPOINT` (empty = in-memory backend, the default), `AGORA_WORKSPACE_S3_ACCESS_KEY`,
`AGORA_WORKSPACE_S3_SECRET_KEY`, `AGORA_WORKSPACE_S3_REGION`, `AGORA_WORKSPACE_S3_PUBLIC_ENDPOINT` (host used in presigned
URLs), `AGORA_WORKSPACE_STORAGE_QUOTA_MB`, `AGORA_WORKSPACE_STORAGE_MAX_OBJECT_MB`.

Routes, behind `AGORA_FLAG_WORKSPACE_STORAGE=1` (OFF by default: the "Agora can read it" point needs product and legal
sign-off first). Member files live under `files/`; other prefixes (e.g. `houseexam/`) are Agora's and are not listed.
| Method | Path | Who |
|---|---|---|
| GET | `/{id}/storage` | member: usage, quota, backend |
| GET | `/{id}/storage/objects?prefix=` | member |
| POST | `/{id}/storage/upload-url` `{key, size, expires?}` | member, human: presigned PUT (413 over quota) |
| POST | `/{id}/storage/download-url` `{key, expires?}` | member: presigned GET |
| DELETE | `/{id}/storage/objects?key=` | group admin, human |

## `api.py`
- `workspace_for_group(db, group_id) -> dict | None` (live workspace; caller checks membership)
- `storage_put(db, group_id, key, data, content_type=...) -> dict` (`{workspace_id, bucket, key, size, etag}`),
  `storage_get(db, group_id, workspace_id, key) -> bytes`, `storage_delete(db, group_id, workspace_id, key)`:
  raise `LookupError` without a live workspace of that group, `storage.QuotaExceeded` / `storage.StorageError` otherwise.
- `tick(db, now=None) -> int`
- `export_user_data(db, user_id) -> dict` (keys, export requests, actions; never workspace contents)

## Events
Publishes `workspaces.state_changed` `{workspace_id, group_id, from, to, action}` and `notify` events
(`workspaces.low_balance`, `.grace`, `.paused`, `.resumed`, `.export_requested`). Consumes `group.member_left`
(expire that member's mesh devices) and its own `workspaces.state_changed` (`to == "ended"`: wipe the storage bucket).
Registers governance actions `workspaces.set_upload_rules` and `workspaces.end` at startup (if available).

## Depends on (lazy, degrade gracefully)
`payments.api.get_or_create_wallet / wallet_balance / charge_wallet` (missing -> workspace stays
`awaiting_funds`; no free servers), `governance.api.propose / register_action` (missing -> admin-only),
`agora.core.groups.post_to_group`.

## Stubbed / not done
Real provisioning (fake by default; Vultr unverified live), DNS records for `ws-<id>.<AGORA_WORKSPACES_DOMAIN>`, Vultr reseller terms,
pay-it-forward pool and sponsors (fair-share split only), private AI and publish/fork ideas, image/package
versions in templates (marked UNVERIFIED), rendered cloud-init never booted on a real VM. Every template x
{public, mesh} x {encrypted, plain} rendering passes `cloud-init schema` (cloud-init 26.2, Ubuntu 24.04) and every
embedded shell script passes `bash -n` (`tests/workspaces/test_live_cloud_init.py`); that proves the user-data is
schema-valid, **not** that it provisions a working server.

## Live harness
`scripts/live_workspaces.sh all` (up, test, down): `infra/live-local/workspaces.yml`, project `agora-live-ws`, ports
127.0.0.1:58300 (MinIO, Bitnami legacy build of release 2025-05-24 because `minio/minio` is no longer pullable from
Docker Hub) and :58310 (Headscale), tmpfs only. Live tests skip unless the script sets their `AGORA_LIVE_WS_*` env.


## Own servers (bring your own machine) and the private mesh
Files: `ownserver.py` (enrolment, heartbeats, detach, devices), `ownscript.py` (install script built from the same
`infra/workspace-templates/`), `own_routes.py`, `mesh.py` (`MeshProvider`, `FakeMeshProvider`, `HeadscaleProvider`,
`TailscaleProvider` stub, `build_acl`, `acl_allows`). Headscale deployment: `infra/headscale/`.

**Flag:** own-server routes need `AGORA_FLAG_OWN_SERVER=1` (404 `feature not enabled` otherwise). Optional flat platform fee
flag `AGORA_FLAG_OWN_SERVER_FEE=1` is stored only; nothing charges it. Mesh device routes work for any workspace.

Provider `own_server`: `enrolling -> active -> unreachable -> detached`. No wallet, no billing, no provider calls.
1. Admin (human) `POST /groups/{id}/own-server` `{template, declaration{administrator, policy_reference,
   attested_environment, attestation_note}, admin_keys[], encrypted_volume=false}`. Returns the install script ONCE
   (contains a single-use token, 1 hour; only its hash is stored). `POST /{id}/own-server/token` issues a new one.
2. The script (root, Debian/Ubuntu; touches no firewall or disk unless opted in) generates an Ed25519 key on the machine,
   calls `POST /own/{id}/enrol {token, machine_public_key, proof}` (proof = signature over `agora-enrol-v1\n<ws>\n<sha256(token)>`),
   gets a one-time mesh key, joins the mesh, runs the same Nextcloud/JupyterHub/code-server stack, ClamAV/mat2 upload hook
   and encrypted-volume setup as rented servers (volume optional), and starts a 5 minute heartbeat timer.
3. `POST /own/{id}/heartbeat` with headers `X-Agora-Seq`, `X-Agora-Timestamp`, `X-Agora-Signature`; signature over
   `agora-heartbeat-v1\n<ws>\n<seq>\n<ts>\n<sha256(body)>`. Replays, stale timestamps, tampering and wrong keys all get the same 403.
   The first valid heartbeat makes it `active`; the body is reduced to a whitelist of counters (no file or user data).
4. `tick` marks `unreachable` after 3 missed heartbeats (admins notified) and back to `active` on the next one; an enrolment
   that never completes becomes `detached`. `POST /{id}/own-server/detach` (admin, human) or ending the workspace detaches:
   mesh nodes expired, public key dropped, **nothing on the machine is touched** (`sudo agora-detach` stops helper services).

**The declaration is the group's own statement. Agora verifies nothing**: not the machine, the administrator, the policy
reference or any "attested environment" claim. Regulated data (for example NIH controlled-access data) needs an environment
the group's institution has approved; Agora does not certify one.

Mesh: `POST /{id}/mesh/devices {label}` (member, human) returns a 15 minute single-use key once; `GET /{id}/mesh/devices`;
`DELETE /{id}/mesh/devices/{device_id}` (owner or admin); staff `POST /mesh/policy/sync`. `handlers.py` subscribes to
`group.member_left` and expires that member's keys and nodes. Rented servers join the mesh by default (mesh-only, public
80/443 closed); `AGORA_WORKSPACES_ACCESS=public` or any mesh failure gives public Caddy TLS.
Env: `AGORA_MESH_PROVIDER` (`fake` default | `headscale` | `tailscale`), `AGORA_HEADSCALE_URL`, `AGORA_HEADSCALE_API_KEY`,
`AGORA_HEADSCALE_PUBLIC_URL`, `AGORA_MESH_DOMAIN`, `AGORA_PUBLIC_URL`.
New `api.py`: unchanged (`workspace_for_group` now also returns own-server workspaces; `provider` tells which).
Events: still only `workspaces.state_changed` (now with the own-server states) and notify kind `workspaces.unreachable`.
Not built: node reconcile/alert job, DNS names for
mesh hosts, mobile client for device keys. `TailscaleProvider` stays a deliberate "manage it in your own tailnet" stub
(Agora never holds a group's Tailscale key).

**Headscale, verified live (2026-12-06, Headscale v0.29.7 + Tailscale v1.104.7, `scripts/live_workspaces.sh`):** Agora's
`HeadscaleProvider` creates the group user, pushes the generated ACL (read back equal), mints a single-use tagged key,
a real `tailscaled` registers with it (gets a 100.64.x address, the group's tag, the key marked used), the node is listed
for its group only, a spare key is expired, the node is expired (the client drops to `NeedsLogin`) and deleted. The
member-device route flow (`POST /{id}/mesh/devices` -> join -> `DELETE`) ran end to end against it too. Facts learned
(and fixed): pre-auth keys take the numeric user id; key expiry takes the key id; tagged nodes belong to Headscale's
`tagged-devices` user so nodes are matched by tag; Headscale will not start with an empty DERP map; `tagOwners` does not
stop an API-key holder from minting any tag (isolation relies on Agora only minting the group's own tags).

## Fair share by usage, sponsors, pay-it-forward pool (`fairshare.py`, `fair_routes.py`)
- Billing split mode `usage`: `PUT /{id}/usage {usage:{user_id: units}, period?}` (admin, human; members only, integers) and
  `GET /{id}/usage` (member) give shares in basis points summing to exactly 10000 (largest remainder); `/shares` then
  splits the monthly price exactly by those. Equal split until a report exists. Usage comes from an admin for now (no
  signed server-side usage report for rented servers yet; own servers could add one to the signed heartbeat).
- Flag `AGORA_FLAG_WORKSPACE_SPONSORS=1` (OFF: money between users needs FINTRAC/RPAA review): `POST /{id}/sponsors`
  `{beneficiary_user_id, max_monthly_minor}`, `DELETE /{id}/sponsors/{sid}`, `POST /{id}/sponsors/settle` (admin: moves each
  sponsor's cover, capped, into the group wallet via `payments.api.transfer_between_wallets`, idempotent per period; the
  sponsor's standing cap is the consent; settlement is NOT yet called by `tick`), `POST /pool/donate {amount_minor}`,
  `POST /pool/grant` (staff only: a human reviewer decides who qualifies; Agora computes no eligibility). Records only: Agora
  never holds funds.
- Lab templates added: `lab-bioinformatics`, `lab-gpu-ml` (the GPU one needs a GPU server with NVIDIA toolkit, prepared by a human).
