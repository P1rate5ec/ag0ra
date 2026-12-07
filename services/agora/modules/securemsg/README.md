# securemsg: end-to-end encrypted messages (OpenPGP; post-quantum suite off by default)

Private one-to-one and small-group messages that **Agora cannot read**. Keys are made and kept on members' devices.
The server is a key directory plus a sealed mailbox: it stores public keys and opaque ciphertext, deletes each item
when the recipient device acknowledges it, and purges anything undelivered after `AGORA_SECUREMSG_RETENTION_DAYS`
(default 14, max 30).

**Why this is not inside the chat engine.** The chat engine runs unmodified and stores messages in plaintext, and its
admins and backups can read them. Secure messages therefore never pass through it, not even as ciphertext (that would
still leak who talks to whom into its logs). They live only in this module. Group chat and topic streams stay in the
chat engine and must be described to members as "private to the group", not "end-to-end encrypted".

**Status: prototype. Unaudited. Needs an outside cryptography review before any member relies on it** (see
docs/NEEDS_HUMAN.md). Tested only with unit tests and cross-language fixtures (Python reference <-> web client).

## Two modes
| Mode | Who it is for | Crypto | Quantum-safe |
|---|---|---|---|
| `agora-e2e/v1` ("PQ hybrid", OFF unless `AGORA_SECUREMSG_PQ=1`) | everyone, once enabled; built into the web client | X-Wing KEM (ML-KEM-768 + X25519), Ed25519 AND ML-DSA-65 signatures, HKDF-SHA256, AES-256-GCM | Confidentiality yes (hybrid: safe if either ML-KEM or X25519 holds). Signatures hybrid too. |
| `openpgp` (live default) | every member; especially those who already use PGP (GnuPG, Sequoia, Proton, Thunderbird) or want to bring their own key | Whatever their key uses; Agora's web client makes RFC 9580 v6 Curve25519 keys, AEAD, sign-then-encrypt | No (classical) until openpgp.js can generate draft-ietf-openpgp-pqc keys |

The server refuses a PGP **private** key if someone pastes one, and keeps public keys only.

## Which mode is live
**OpenPGP is the live mode.** The built-in post-quantum suite `agora-e2e/v1` is kept in the code and tested, but the
server refuses it unless `AGORA_SECUREMSG_PQ=1` (the founder, 2026-12-06). It stays off until the founder's PQP work is finished
and tested; PQP code is not used anywhere in this module.

## Protocol `agora-e2e/v1` (implement byte-exact; references: `protocol.py`, `web/src/lib/securemsg/protocol.ts`)
Base64 = standard alphabet with padding. `canonical(x)` = JSON, keys sorted, separators `,` `:`, UTF-8, no ASCII escaping.

1. **Device keys** (made on the device, never uploaded): Ed25519 seed (32 B), ML-DSA-65 seed (32 B), and signed
   **prekeys**, each an X-Wing seed (32 B) with a random id. X-Wing key generation follows the draft: `SHAKE256(seed, 96)`,
   bytes 0..63 = ML-KEM-768 seed (d||z), 64..95 = X25519 private key; public key = `pk_M (1184) || pk_X (32)` = 1216 B.
2. **Bundle** (public, `POST /v1/securemsg/devices`):
   `{"suite","ik_ed25519","ik_mldsa65","prekey":{"id","pk","sig":{"ed25519","mldsa65"}}}`, both signatures over
   `"agora-e2e/v1|prekey|" + id + "|" + pk`. Both must verify (the server checks too). Rotate the prekey about weekly
   (`PUT /devices/{id}/prekey`, identity keys must not change); keep the last 3 seeds, erase older ones.
3. **Send.** `header = {"v":1,"suite":"agora-e2e/v1","conv":<client random id>,"msg":<16 random bytes, urlsafe b64>}`,
   `aad = canonical(header)`. `inner = {"from_user","from_device","sent","body","recipients":[sorted device ids]}`;
   `inner.sig` = hybrid signature over `"agora-e2e/v1|msg|" + SHA256(aad) + SHA256(canonical(inner without sig))`.
   Pad `canonical(inner)` as `u32be(len) || data || zeros` up to the first bucket of 256, 1 KiB, 4 KiB, 16 KiB,
   64 KiB, 256 KiB. `ciphertext = AES-256-GCM(K, nonce, padded, aad)` with random 32-byte K and 12-byte nonce.
   For each recipient device (include your own other devices): `(ss, kem_ct) = XWing.Encaps(prekey.pk)`,
   `kek = HKDF-SHA256(ikm=ss, salt=SHA256(aad), info="agora-e2e/v1|wrap|" + device_id + "|" + prekey.id, 32)`,
   `wrapped_key = {"prekey", "kem_ct", "nonce", "ct": AES-256-GCM(kek, nonce, K, aad)}`.
4. **Receive.** Find the prekey seed, decapsulate, unwrap K, decrypt, unpad, verify the hybrid signature with the
   sender device's identity keys, check `from_user` equals the server's `sender_user_id` and that your device id is
   in `recipients`. Any failure: show nothing.
5. **Safety number.** Per user: `h = "agora-e2e/v1|fp|" + user_id`; for each device's `ik_ed25519||ik_mldsa65`
   (sorted bytewise) `h = SHA512(h || key)`; `fp = SHA512(h)[:30]`. The number is the two fps sorted, each cut into six
   5-byte chunks, each `int % 100000` as 5 digits: 60 digits. It changes when a device is added or removed, never on
   prekey rotation. Clients must show a clear warning when a verified contact's number changes.

## Routes (under /v1; all `require_human`: AI agents never hold E2E keys)
Other people's user and device ids are only ever in request bodies, never in URLs, so access logs cannot record who
looked up whom.
- `GET /securemsg/config` `{suites, default_suite, pq_enabled, retention_days, max_devices, min_expiry_seconds}`:
  clients offer the post-quantum suite only when `pq_enabled` is true.
- `POST /securemsg/devices` register a device (`suite` + `bundle`, or `suite:"openpgp"` + `openpgp_key`). Max 10 active.
  Notifies the owner ("a new device can now read your secure messages"): the tripwire for a stolen session.
- `GET /securemsg/devices/me`, `PUT /securemsg/devices/{id}/prekey`, `DELETE /securemsg/devices/{id}` (drops its pending mail)
- `POST /securemsg/bundles/query {user_ids}` public bundles of people you may contact (self, a connection, or a shared
  group; never if either side blocked). Others are omitted silently, so it is not a membership oracle.
- `POST /securemsg/conversations/new-id` a random conversation id (clients may make their own)
- `POST /securemsg/messages {mode, header, nonce, ciphertext, deliveries:[{device_id, wrapped_key}], expires_in_seconds?}`
  header must be exactly `{v,suite,conv,msg}`. Unknown and not-allowed devices get the same error. Recipients get a
  content-free notification ("New secure message": no sender, no preview).
- `POST /securemsg/inbox/fetch {device_id}` (items carry `expires_at`), `POST /securemsg/inbox/ack {device_id, delivery_ids}` (ack deletes)

## What the server still sees (be honest with members)
Who sends to whom and when, message size bucket, number of devices, IP addresses (unless they use Tor or a VPN).
It does not see content, subject, the sender's signature, read status or the exact length.

## Known limits (v1) and the plan
- **Forward secrecy is per prekey, not per message**: a stolen device plus a stolen prekey seed opens mail sent to that
  prekey until it is rotated and erased (about a week). No post-compromise healing. v2: move to MLS (RFC 9420) with
  the IETF ML-KEM cipher suites (draft-ietf-mls-pq-ciphersuites), via an audited library, for groups and healing.
- The server is trusted to hand out the right keys until members compare safety numbers. Key transparency is v2.
- Sender identity is visible to the server (no sealed sender yet).
- The web client (`web/src/app/(app)/secure`, `web/src/lib/securemsg/client.ts`) keeps device keys and the local
  message archive in one passphrase-wrapped blob (PBKDF2-SHA256 310k + AES-256-GCM) in localStorage; nothing
  secret is sent. Disappearing-message times travel inside the signed plaintext so the server cannot change them. Browser JS crypto cannot promise constant-time behaviour.
- `@noble/post-quantum` (web) is self-audited only; pyca/cryptography (OpenSSL 3.5+) is used on Python.

## api.py
- `has_secure_device(db, user_id) -> bool`
- `export_user_data(db, user_id) -> dict` (public keys only)
- `PERIODIC_JOBS`: `securemsg.purge_expired` hourly

## Events
Publishes `securemsg.device_changed {user_id}` and `notify` (`securemsg.new_device`, `securemsg.new`).
Consumes `user.deleted` (erases devices and pending mail).
