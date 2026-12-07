#!/usr/bin/env bash
# Create infra/.env from infra/.env.example and replace every CHANGE_ME with a strong random value.
# Re-running keeps existing values (it only touches CHANGE_ME lines); pass --force to start over.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ "${1:-}" == "--force" || ! -f .env ]]; then cp .env.example .env; fi
chmod 600 .env
rand() { openssl rand -hex "${1:-32}"; }
tmp="$(mktemp)"
while IFS= read -r line; do
  if [[ "$line" == *=CHANGE_ME ]]; then
    key="${line%%=*}"
    case "$key" in
      # Mastodon ActiveRecord encryption keys and Rails secrets: long hex.
      MASTODON_SECRET_KEY_BASE|MASTODON_OTP_SECRET|ZULIP_SECRET_KEY) val="$(rand 64)" ;;
      # MinIO secret keys must be >= 8 chars; access keys are alphanumeric.
      MINIO_APP_ACCESS_KEY) val="$(rand 10)" ;;
      # Fernet key: urlsafe base64 of 32 random bytes.
      AGORA_SECRETS_KEY) val="$(openssl rand -base64 32 | tr '+/' '-_')" ;;
      *) val="$(rand 24)" ;;
    esac
    echo "$key=$val" >>"$tmp"
  else
    echo "$line" >>"$tmp"
  fi
done <.env
mv "$tmp" .env
chmod 600 .env
# Per-service env files (infra/env/*.env.example -> *.env): same CHANGE_ME replacement, existing files are kept.
for ex in env/*.env.example; do
  [[ -e "$ex" ]] || continue
  f="${ex%.example}"
  [[ -f "$f" ]] || cp "$ex" "$f"
  chmod 600 "$f"
  tmp="$(mktemp)"
  while IFS= read -r line; do
    if [[ "$line" == *=CHANGE_ME ]]; then echo "${line%%=*}=$(rand 24)" >>"$tmp"; else echo "$line" >>"$tmp"; fi
  done <"$f"
  mv "$tmp" "$f"; chmod 600 "$f"
done
echo "infra/.env written. Still empty by design: VAPID keys, bridge bot credentials, OAuth client ids (see docs/RUNBOOK.md)."
