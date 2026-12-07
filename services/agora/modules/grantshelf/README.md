# grantshelf: The Grant Shelf

Lend real grant applications privately: client-side encrypted, view-only, watermarked, expiring, revocable, logged.
**Ships OFF**: set `AGORA_FLAG_GRANTSHELF=1` (routes return 404 `{"detail": "feature not enabled"}` otherwise).
Reason: funders' confidentiality terms vary; legal review needed (docs/NEEDS_HUMAN.md). Not legal advice.

## Design
- Crypto is the `vault` module's `agora-vault/v1` protocol (X25519 + HKDF + AES-256-GCM). Keys come from the vault key
  registry (`vault.api.public_key`; borrowers register with `PUT /v1/vault/keys/me`). Vault's own shares require a
  connection and a VaultEntry, so this module keeps its own ciphertext, loans and access log (board note 1131).
- Lender: adds an application record (funder, scheme, year, field, outcome funded/not_funded, score band, audience),
  ticks the redaction checklist and uploads each lendable part (`full_text`, `aims_page`, `reviewer_summary`)
  encrypted. Hash is sealed (`seal.api.seal_hash`).
- Borrower: searches metadata only (never content), requests a loan; the lender sees the borrower's pen-name persona,
  fields and career stage. On approval the lender's client wraps the entry key to the borrower's key
  (`GET /loans/{id}/borrower-key`) and posts the envelope; expiry 1 h to 30 days. Borrower must accept the terms before
  the content route opens; each loan has its own `watermark_id`; every view or denial is logged.
- Audience per application: `everyone`, `connections`, `field` (audience.fields), `career_stage` (audience.career_stages).
  Borrowers need a profile; blocked pairs are excluded.
- Limits: honest-client enforcement only (screenshots cannot be prevented); 5 loan requests per day per borrower.

## Routes (under /v1/grantshelf)
`GET /redaction-checklist`; `POST /applications` (human); `GET /applications/mine`;
`PUT|GET /applications/{id}/docs/{part}` (lender); `DELETE /applications/{id}`; `GET /search?funder&scheme&field&year`;
`POST /applications/{id}/loans`; `GET /loans/incoming|mine`; `GET /loans/{id}/borrower-key`; `POST /loans/{id}/approve|decline|revoke`
(lender, human); `POST /loans/{id}/accept-terms`; `GET /loans/{id}/content` (borrower); `GET /loans/{id}/access-log` (lender);
`POST /loans/{id}/thanks` (borrower, calls `assists.api.give`; degrades if assists is missing).

## api.py
`export_user_data(db, user_id)`, `delete_user_data(db, user_id)` (withdraws applications, deletes ciphertext, revokes loans).

## Events
Publishes `grantshelf.requested`. Consumes `user.deleted`. Notifications: `grantshelf.request`, `grantshelf.approved`.

## Not done
"Lend one, borrow three" credit rule; per-lender search quotas; reviewer-summary-specific redaction guidance;
multi-device vault key sync (inherited from vault).
