# vault: Idea Vault with proof of priority

A private space for unpublished ideas and data (spec: Standout 1; privacy promise, Encryption bullet).
**Encrypted on the member's device** (not independently reviewed yet, so the copy must not say "end-to-end
encrypted" until an outside review is done): the server stores only client-encrypted ciphertext, wrapped keys and the SHA-256 the
client supplies. Each entry gets a hash-only seal (`seal.api.seal_hash`), so the timestamp proves the content
existed no later than that time, without the server ever seeing it. Entries can be shared with one connection,
view-only, watermarked and expiring.

**Needs an external security review before launch** (see docs/NEEDS_HUMAN.md). Known limits: the server cannot
check that the supplied sha256 matches the plaintext (the owner can check, and a third party can check once the
content is disclosed); "view-only" and the watermark are enforced by honest clients only (a recipient can always
screenshot); no forward secrecy for identity keys; one identity key per user (multi-device key sync is TODO; lost-device recovery: see "Key recovery");
public keys are distributed by the server: members can compare fingerprints / safety numbers (see "Key changes"), but the web client
itself is served by Agora, so a malicious server could still ship bad JavaScript; revocation cannot un-see content already opened;
replacing a key with `PUT /keys/me` makes envelopes wrapped to the old key unreadable, so clients must re-wrap their entry keys first.

## Key changes (audit H8)
A key can no longer be replaced silently. `PUT /vault/keys/me`:
- first key: just `{public_key}`. The same key again: no-op (another device, a restore).
- a different key: needs `expected_fingerprint` = fingerprint of the current key (else 409 `{code: "key_exists",
  current_fingerprint}`) AND a sign-in within the last 5 minutes (token `auth_time`, `iat` as fallback; else 401
  `{code: "reauth_required", max_age: 300}`; the web client then re-runs the OIDC flow with `max_age=0&prompt=login`).
- on replacement: history row kept (`vault_key_history`: fingerprint, created_at, retired_at), the member gets
  `security.vault_key_changed`, every connection (not blocked) gets `vault.contact_key_changed`, owners whose recovery
  shares this member holds get `security.vault_recovery_contact_key_changed`, event `vault.key_changed` is published,
  and open shares to the member are marked `recipient_key_changed` (they were wrapped to the old key).
- **Cool-down (warning, not a lock-out):** for 72 hours after a change, `POST /entries/{id}/shares` to that member
  is refused (409) unless the sharer sends `acknowledge_key_change: true`; the web shows the warning and the safety
  number first. A lock-out was not chosen because a member who really lost a device must be able to receive again
  the same day; the alerts plus the explicit acknowledgement are the defence against a stolen session.
- Shares may send `recipient_fingerprint` (the key the client wrapped to); a mismatch is a 409.

**Fingerprint** = hex `SHA-256("agora-vault/v1|fingerprint" || raw 32-byte public key)`.
**Safety number** = `SHA-512("agora-vault/v1|safety|" + fpLow + "|" + fpHigh)` (fingerprints sorted), 12 groups of 5
digits: big-endian uint of bytes `[5i, 5i+5)` mod 100000. Web: `web/src/lib/vault/fingerprint.ts` (same vectors as
Python). Clients compute both from the key they actually wrap to; the server's copies are a convenience. Per-viewer
verification (`vault_key_verifications`) records the fingerprint a member compared out of band; status becomes
`changed` when the contact's key no longer matches it.

## Crypto protocol `agora-vault/v1` (implement this byte-exact on web and mobile)
Primitives: X25519, HKDF-SHA256, AES-256-GCM (12-byte nonce, 16-byte tag appended to ciphertext, as WebCrypto
and libsodium's `crypto_aead_aes256gcm` / `cryptography`'s AESGCM produce). Base64 = standard alphabet with padding.
Python reference implementation: `protocol.py` (used by the tests).

1. **Identity key**: each user generates an X25519 key pair on the device; the private key never leaves it
   (store in Keychain/Keystore/IndexedDB non-extractable where possible). Register the public key (raw 32 bytes,
   base64): `PUT /v1/vault/keys/me {"public_key"}`.
2. **Entry key** `K`: 32 random bytes per entry.
3. **Content**: `nonce` = 12 random bytes; `ciphertext = AES-256-GCM(K, nonce, plaintext, aad="agora-vault/v1|content")`.
   Content commitment (sent in the `sha256` field, name kept for compatibility), `commit_alg`:
   - `"hmac-sha256-salted/v2"` (current web client, Kimi H3): `salt` = 32 random bytes,
     `sha256 = hex(HMAC-SHA256(key=salt, "agora-vault/v2|commit|" || plaintext))`. The salt goes ONLY inside
     `encrypted_meta` as `commit_salt` (b64), so the sealed value cannot be dictionary-tested without K. To prove
     content to a third party, reveal the plaintext and that entry's salt (`protocol.verify_commitment`).
     `encrypted_meta` is required for v2.
   - `"sha256"` (legacy, default when omitted; current mobile client): `hex(SHA-256(plaintext))`. Accepted so older
     clients keep working, but guessable content can be tested offline against it; entries report
     `commitment_legacy: true`. Rows created before migration `c4f2a8e6b1d3` are all `"sha256"`.
   `encrypted_meta` (`{"commit_salt"?, "title"?}`) is `{"nonce": b64, "ct": b64}` with
   `AES-256-GCM(K, nonce, utf8 JSON, aad="agora-vault/v1|meta")`; the server stores it opaque.
4. **Wrap `K` to a public key `R`** (used for the owner's own copy and for each share):
   ```
   (e, E) = fresh ephemeral X25519 key pair          E, R = raw 32-byte public keys
   ss     = X25519(e, R)
   kek    = HKDF-SHA256(ikm=ss, salt=E || R, info="agora-vault/v1|wrap", length=32)
   n      = 12 random bytes
   ct     = AES-256-GCM(kek, n, K, aad=E || R)
   envelope = {"v": 1, "alg": "x25519-hkdf-sha256-aes256gcm", "epk": b64(E), "nonce": b64(n), "ct": b64(ct)}
   ```
   Unwrap with the private key `r`: `ss = X25519(r, E)`, same HKDF and AES-GCM with `aad = E || R` (R = own public key).
5. **Create**: `POST /v1/vault/entries {ciphertext, nonce, owner_wrapped_key: envelope-to-self, sha256, commit_alg?, kind, encrypted_meta?}`.
6. **Share**: fetch the recipient's key `GET /v1/vault/keys/{user_id}` (only visible between connections), unwrap `K`
   locally, wrap it to the recipient, `POST /v1/vault/entries/{id}/shares {recipient_id, wrapped_key, expires_in_hours | expires_at}`.
7. **Open a share**: `GET /v1/vault/shares/{id}/content` returns ciphertext, nonce, wrapped_key (to the recipient),
   `watermark_id`. Clients must render the watermark id (and the viewer's name) over every view, disable
   export/copy, and drop decrypted content from memory when closed.

## Routes (under /v1)
- `PUT /vault/keys/me` (human) register own X25519 public key; replacing needs `expected_fingerprint` + recent sign-in (see "Key changes")
- `GET /vault/keys/me/history` my key history (fingerprints, created/retired)
- `GET /vault/keys/{user_id}` self or a connection (not blocked), else 404; includes `fingerprint`, `changed_at`, `recently_changed`
- `GET /vault/keys/{user_id}/fingerprint` the above + my `verified_fingerprint`, `status` verified | unverified | changed
- `GET /vault/keys/{user_id}/safety-number` safety number for (my key, their key)
- `POST /vault/keys/{user_id}/verify {fingerprint}` (human) record that I compared it (409 if not current); `DELETE` forgets it
- `POST /vault/entries` create (returns id, sha256, seal_id, timestamp; no content echo)
- `GET /vault/entries` own list (no content) / `GET /vault/entries/{id}` own entry with ciphertext
- `DELETE /vault/entries/{id}` (human) delete entry and its shares; the seal (commitment + timestamp) remains as
  evidence. A v2 commitment is useless without the salt, which is deleted with the entry; a legacy `sha256` seal
  keeps its unkeyed hash (the append-only chain and external timestamps commit to it)
- `GET /vault/entries/{id}/proof` seal proof bundle (offline-verifiable, see seal README)
- `POST /vault/entries/{id}/shares` (human) share with a connection; max 90 days, default 72 h; optional
  `recipient_fingerprint`, `acknowledge_key_change` (needed for 72 h after the recipient changed key)
- `GET /vault/entries/{id}/shares`, `GET /vault/entries/{id}/access-log` owner only
- `POST /vault/shares/{id}/revoke` owner only
- `GET /vault/shared-with-me` active shares for me
- `GET /vault/shares/{id}/content` recipient only; 410 when expired/revoked/blocked (logged as denied_*)

## Key recovery `agora-vault-recovery/v1`
A lost device used to mean a lost vault. Members can now set up two optional ways back in. Agora still cannot read
anything: the recovery key, the shares and the identity private key exist in the clear only on members' devices.
Client reference: `recovery_protocol.py` (Python, used by tests and to make web vectors), web: `web/src/lib/crypto/`
(`recovery.ts`, `shamir.ts`, checked against `__tests__/recovery-vectors.json`). Server: `recovery.py`, `recovery_router.py`.
**Needs an external security review before real use.**

1. **Recovery key** `RK`: 32 random bytes made on the device. Shown once as 14 groups of 4 Crockford base32 characters
   (`0-9A-Z` without I L O U; parsing ignores case, spaces and dashes and reads I/L as 1, O as 0): 52 characters for
   the 256 bits (last 4 bits zero) + a checksum group (first 20 bits of `SHA-256("agora-vault-recovery/v1|checksum" || RK)`).
   The member must type one random non-checksum group back before the backup is uploaded.
2. **Keys**: `K_x = HKDF-SHA256(ikm=RK, salt="agora-vault-recovery/v1", info="agora-vault-recovery/v1|" + x, 32)` for
   x in `backup`, `check`. RK is uniformly random, so no slow KDF is needed.
   `key_check = b64(HMAC-SHA256(K_check, "agora-vault-recovery/v1|key-check"))` lets a client spot a wrong key at once
   (it reveals nothing useful about a 256-bit key).
3. **Backup**: `AES-256-GCM(K_backup, nonce 12 random bytes, utf8 JSON bundle, aad="agora-vault-recovery/v1|backup|" + user_id)`;
   bundle `{"v": 1, "created", "vault": {"private_key": b64 raw 32, "public_key": b64}, "securemsg"?: opaque}`.
   The web client reads the private key from the passphrase-wrapped copy (asks the vault passphrase), because the
   unlocked key is non-extractable. Restore: decrypt, re-wrap under a new passphrase into the same IndexedDB storage
   the vault uses; if the registered public key differs, the restored key is registered again.
   Server stores `{version, ciphertext, nonce, key_check, created_at, updated_at}` only. Replacing the backup with a
   different `key_check` deletes the trusted-contact shares (they belong to the old key).
4. **Trusted contacts**: RK is split with Shamir over GF(2^8) (AES polynomial 0x11B; share = `[x] || y`, x = 1..n),
   n = 3..5, t = 2..n (UI default 2 of 3, 3 of 4, 3 of 5). Each share is wrapped (agora-vault/v1 wrap, step 4 above)
   to the contact's vault key as utf8 JSON `{"v":1,"owner_id","x","t","y": b64,"key_check"}`. `owner_id` stops a
   server from getting a contact to re-wrap someone else's share. Contacts must be connections, not blocked, with a vault key.
5. **Recovery request** (new device, signed in): the device makes a temporary X25519 key (non-extractable, kept in
   IndexedDB) and sends its public key. The owner gets `security.vault_recovery_started` (emailed at once) and each
   contact `vault.recovery_request`. The requester's screen shows a **safety code**: 8 digits from
   `SHA-256("agora-vault-recovery/v1|verify" || temp_public_key)`; the contact must hear it by call or in person and
   type it before their client re-wraps the share to the temp key (so the server cannot swap in its own key: without
   this check a malicious server holding the backup could collect shares and decrypt it). Contacts approve (re-wrapped
   share, after checking `owner_id`) or decline. Shares are returned to the owner only **24 hours after the request**
   and only while it is open; the owner can cancel from any signed-in device. Requests expire after 7 days. One open
   request per user, at most 3 per 7 days. The requester combines >= t shares, checks `key_check`, decrypts the backup.

Known limits: a person who controls the account AND (has the recovery key, or t colluding contacts) can open the
vault; the 24-hour wait and alerts are the defence against account takeover. The waiting period is server-enforced,
so it relies on Agora being honest. No proactive share refresh; changing contacts re-splits the same RK (old holders
keep old shares of the same key: replace the recovery key to fully revoke them). `securemsg` device seeds can be
put in the bundle, but the web UI does not add them yet.

### Recovery routes (under /v1, all `require_member_human`: AI agents never)
- `PUT|GET|DELETE /vault/keys/me/backup` store/read/delete my backup (DELETE also removes my trusted contacts)
- `PUT /vault/recovery/contacts {threshold, shares: [{contact_id, envelope}]}`, `GET` (metadata), `DELETE`
- `GET /vault/recovery/held` whose shares I hold (owner id, name, threshold; no envelopes)
- `POST /vault/recovery/requests {temp_public_key}` (409 if one is open or no contacts, 429 over the weekly limit)
- `GET /vault/recovery/requests/mine` latest request; `GET /vault/recovery/requests/{id}` owner only; `shares` filled
  only after `release_at`; `POST .../{id}/cancel`, `POST .../{id}/complete` (after release)
- `GET /vault/recovery/requests/incoming` open requests I hold a share for and have not answered (includes my envelope)
- `POST .../{id}/approve {envelope}` / `POST .../{id}/decline` contact only, once, not when blocked (403)

Notifications: `security.vault_recovery_started|approved|declined|contact_left` to the owner, `vault.recovery_contact`,
`vault.recovery_request`, `vault.recovery_cancelled` to contacts.

## api.py
- `public_key(db, user_id) -> str | None`
- `key_fingerprint(db, user_id) -> str | None`
- `has_recovery_backup(db, user_id) -> bool` (for security checklists)
- `entry_seal_id(db, entry_id) -> str | None`
- `entry_owner_id(db, entry_id) -> str | None` (read-only; lets a caller check ownership before citing an entry.
  A share is view-only and gives the recipient no right to cite the entry or see its seal)
- `export_user_data(db, user_id) -> dict` (ciphertext as stored; only the user's client can decrypt; includes `recovery`: backup, trusted contacts, held shares, requests; `key_history`, `verified_keys`)
- `delete_user_data(db, user_id) -> None`

## Events
Publishes `vault.key_changed` {user_id, fingerprint, previous_fingerprint} (+ notifications above),
`vault.entry_created` {entry_id, owner_id, seal_id}, `vault.shared` {share_id, entry_id, owner_id,
recipient_id} (+ notification `vault.shared` to the recipient). Consumes `user.deleted` (deletes entries,
shares to/from the user, the key, the recovery backup, requests and shares held for others (owners are told); seals stay as anonymised hashes via the seal module).

## Depends on
`seal.api.seal_hash/get_seal/proof_bundle`, `requests.api.are_connected` (fails closed if missing), `requests.api.connections_of` (key-change notices),
`moderation.api.is_blocked`.
