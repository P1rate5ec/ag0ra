# tripwire: incident kill switches, honeytokens, decoy groups

Deterministic incident controls. No LLM anywhere in this module. Nothing here bans users, deletes data or
changes firewalls. Operator procedure: `docs/security/INCIDENT_PLAYBOOK.md`; deception design: `docs/security/DECEPTION.md`.

## Kill switches
Names (exact): `agents`, `execution`, `exports`, `payments`, `agent_grants`. Unknown names raise `ValueError`.
A switch is on if listed in env `AGORA_KILL_SWITCHES` (comma-separated; break-glass, read on every call, works
when the DB is unreachable) or its `tripwire_switches` row is on. Missing row = off. If the DB query fails and the
env does not force it, the switch reads as off (logged); use the env var for outage-proof pauses.
Each change publishes `tripwire.switch_changed` (written to `event_log`) and notifies every active human admin.

Wired here: `payments` (payments: `checkout.create_checkout`, `api.charge_wallet`, `api.transfer_between_wallets`,
`splits.cover_from_pool`; escrow: `service.fund`, `settlement.approve_release`, `settlement.cosign`,
`settlement.apply_resolution`, `rules.release_on_check`; `rules.tick` does nothing while paused). Incoming provider
webhooks (money that already moved at the processor), `credit_wallet` and `refund_milestone` are deliberately not
blocked so records are not lost and refunds can still reach buyers. Other switches are wired by their modules.

## Honeytokens
Kinds: `agent_token` (`agt_` + 43 urlsafe chars, same shape as byoagent tokens), `api_key` (`agk_...`),
`s3_key` (`AKIA` + 16 base32, plus a 40-char secret that is not stored), `ssh_key` (real ed25519 OpenSSH key; the
whitespace-free private key text is hashed), `webhook_secret` (`whsec_...`). Only SHA-256 + a 12-char prefix
are stored. The secret is returned once at minting.

`check_presented_token(db, raw, context)` does nothing (no DB) unless the token starts with a decoy prefix. On a
match: `TripwireHit` (token id, placement, IPv4 /24 or IPv6 /48 + keyed HMAC of the IP, path, user agent, time;
never the secret), event `tripwire.hit`, high-priority admin notification, then the safe response: revoke the
presenting BYO agent via `byoagent.api.revoke_agent(db, agent_id, reason, actor_id)` (agent, tokens, OAuth grants, group
grants; in a savepoint; an unknown agent id or a missing byoagent module records a recommendation instead), recommend a Keycloak session revoke for an attributable user, and if `AGORA_TRIPWIRE_AUTOFREEZE`
(default on; `0/false/no/off` disables) turn on `agent_grants`, `exports` and `agents` (which also stops third-party bot webhooks; third-pass N15). Every export route depends on `api.exports_open`.

Hook: `agora.core.auth._principal` calls it (own DB session, lazily imported, only when the bearer token was
rejected as invalid and is decoy-shaped), so a decoy fails auth with the normal 401 and still fires.

## Decoy groups
`mark_decoy_group`; the handler records a hit for `group.member_joined/invited/join_requested/updated/role_changed/
ai_policy_changed/archived` on a decoy id. Alert only, no freeze. Reads/exports: other modules may call
`record_decoy_access`.

## Routes (all `require_admin` + `require_human`), under `/v1/tripwire`
- `GET /switches`, `PUT /switches/{name}` `{on, reason}`
- `POST /honeytokens` `{kind, placement}` (secret shown once), `GET /honeytokens`, `POST /honeytokens/{id}/retire`
- `GET /hits?limit=`
- `PUT /decoy-groups/{group_id}` `{label}`, `DELETE /decoy-groups/{group_id}`

## api.py
`switch_on(db, name) -> bool`, `require_off(db, name)` (HTTP 503 "paused by operator"),
`set_switch(db, name, on, reason, actor_id) -> dict`, `check_presented_token(db, raw, context) -> bool`,
`looks_like_decoy(raw) -> bool`, `mark_decoy_group(db, group_id, label, actor_id)`, `is_decoy_group(db, group_id)`,
`record_decoy_access(db, group_id, action, context) -> bool`, constants `SWITCHES`, `PAUSED_DETAIL`.

## Events
Publishes `tripwire.switch_changed`, `tripwire.honeytoken_minted`, `tripwire.hit`, `tripwire.decoy_marked`,
`tripwire.decoy_unmarked`, and `notify`. Consumes the group events listed above.
