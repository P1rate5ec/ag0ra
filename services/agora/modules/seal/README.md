# seal: the sealing service

Shared building block (spec: "Trust between groups"). Seal something = fingerprint it (SHA-256), optionally
store it encrypted, timestamp it, and release it only when agreed conditions are met. Used by vault,
ipregistry, escrow, Race Radar, Forgetful Referee, Traveling Analysis, Neutral Ground.

A seal is evidence that content with a given hash existed no later than a time. It is **not** a patent,
copyright registration or legal advice; every proof bundle carries that statement.

## Two modes
- **Hash-only** (`seal_hash`, `POST /v1/seal/hash`): the client hashes; the content never reaches the server.
  Use this whenever possible (the vault always does).
- **Payload** (`seal_payload`): the server hashes the bytes. With `store_ciphertext=True` it keeps them encrypted
  with **server-side envelope encryption, which is NOT end-to-end**: AES-256-GCM with a random per-seal key
  (AAD `agora-seal/v1|<seal_id>`), the per-seal key wrapped with AES-256-GCM under the server key
  (AAD `agora-seal-key/v1|<seal_id>`). Server key: env `AGORA_SEAL_SERVER_KEY` (base64 of 32 bytes,
  version label `AGORA_SEAL_SERVER_KEY_VERSION`, default `v1`). Unset = dev key derived from
  `AGORA_INTERNAL_WEBHOOK_SECRET` (key_version `dev-derived`); production must set a real key (KMS later).
  Anyone with the server key and DB can read these payloads.

## Timestamping (`timestamping.py`)
`Timestamper` protocol: `method`, `stamp(db, seal_id, sha256, at) -> (status, data)`, `upgrade(data) -> (status, data)`.
- `local_chain` (always on): append-only table `seal_chain`; each entry commits to the previous one:
  `entry_hash = sha256("agora-seal-chain/v1|{seq}|{prev_hash}|{sha256}|{seal_id}|{at}")`, genesis prev = 64 zeros.
  `verify_chain(db)` walks it. (On Postgres concurrent inserts can collide on the unique `prev_hash`; the request
  fails and can be retried. Publishing the chain head periodically to an external timestamper is a TODO.)
- `rfc3161` (off unless `AGORA_SEAL_TSA_URL`): DER TimeStampReq (sha256, nonce, certReq) -> stores the TSR bytes.
- `opentimestamps` (off unless `AGORA_SEAL_OTS_CALENDARS`, comma-separated): POST digest to `<cal>/digest`,
  pending; `upgrade` GETs `<cal>/timestamp/<digest>`.
- External calls go through an injectable transport: `timestamping.set_transport(fn)` with
  `fn(method, url, body, headers) -> bytes`; `timestamping.http_transport` is the real one (httpx), used when
  `AGORA_SEAL_TIMESTAMP_NETWORK=true` (an injected transport always wins). Default transport refuses network, so failures are stored as `pending`/`failed` proofs, never block sealing.
- Job: `api.upgrade_pending_proofs(db)` completes pending/failed external proofs (run from a worker/cron; not
  scheduled yet).

## Release policies
`{"type": "all_of" | "k_of_n", "approvers": [user ids], "k": int, "not_before": iso time | None}`.
Released when (now >= not_before) and enough approvers approved (all for all_of, k for k_of_n). No policy =
never released to others (the owner can still read their own payload with `owner_payload`).
Events: `seal.created` {seal_id, owner_id, kind, sha256}, `seal.released` {seal_id, owner_id, kind}.

## api.py
- `seal_payload(db, owner_id, payload: bytes, kind, meta=None, store_ciphertext=False, release_policy=None) -> dict`
- `seal_hash(db, owner_id, sha256_hex, kind, meta=None, release_policy=None) -> dict` (raises ValueError on bad hash/policy)
- `get_seal(db, seal_id) -> dict | None`
- `verify_payload(db, seal_id, payload: bytes) -> bool`, `verify_hash(db, seal_id, sha256_hex) -> bool`
- `approve_release(db, seal_id, user_id) -> dict` (LookupError if missing, PermissionError if not an approver)
- `is_released(db, seal_id) -> bool`
- `release_payload(db, seal_id) -> bytes | None` (plaintext once released; caller checks who may receive it)
- `owner_payload(db, seal_id, user_id) -> bytes | None`
- `proof_bundle(db, seal_id) -> dict | None`; `verify_bundle(bundle, content=None, sha256_hex=None) -> {"ok", "checks"}`
- `verify_chain(db) -> {"ok", "length", "head", "broken_at"}`; `upgrade_pending_proofs(db, limit=200) -> int`
- `export_user_data(db, user_id) -> dict`; `delete_user_data(db, user_id) -> int`

Seal dict: `seal_id, owner_id, kind, sha256, meta, created_at, release_policy, approvals, released, released_at,
has_ciphertext, timestamp {at, methods {method: status}, chain_seq, chain_entry_hash}`.

## Routes (under /v1)
- `POST /seal/hash` {sha256, kind, meta, release_policy} create a hash-only seal
- `GET /seal/mine` own seals
- `GET /seal/{id}` owner or approver only (others 404)
- `POST /seal/{id}/approve` approver, human only
- `POST /seal/{id}/verify` {sha256} -> {matches}
- `GET /seal/{id}/proof` exportable proof bundle (owner/approver)
- `GET /seal/{id}/payload` server-encrypted payload as base64: owner any time, approvers once released (403 before)
- `POST /seal/verify-bundle` {bundle, sha256} stateless check

## Offline verification
`verify.py` uses only the Python standard library: `python verify.py bundle.json <file-or-sha256>`.
It checks the content hash and recomputes the chain entry; RFC 3161 tokens need `openssl ts -verify` for the
signature; OpenTimestamps proofs need the `ots` client.

## Events consumed
`user.deleted` {user_id}: drops ciphertext, keys and meta; keeps hash + chain entry; owner becomes `"deleted"`.
