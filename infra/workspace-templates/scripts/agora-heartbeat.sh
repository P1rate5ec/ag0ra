#!/usr/bin/env bash
# Signed heartbeat to Agora. Runs from a systemd timer every 5 minutes. Sends only counters and service up/down flags,
# never file names, users or content. The Ed25519 private key never leaves this machine (/etc/agora/machine.key).
set -euo pipefail
umask 077
CONF=/etc/agora/own-server.json
BASE="$(jq -r .agora_url "$CONF")"; WS="$(jq -r .workspace_id "$CONF")"
KEY=/etc/agora/machine.key; SEQ_FILE=/var/lib/agora/heartbeat.seq
mkdir -p /var/lib/agora
SEQ=$(( $(cat "$SEQ_FILE" 2>/dev/null || echo 0) + 1 )); echo "$SEQ" > "$SEQ_FILE"
TS="$(date +%s)"
svc() { if docker ps --format '{{.Names}}' | grep -q "$1"; then echo true; else echo false; fi; }
BODY="$(mktemp)"; MSG="$(mktemp)"; trap 'rm -f "$BODY" "$MSG"' EXIT
jq -nc --arg v "1" --arg ip "$(tailscale ip -4 2>/dev/null | head -n1 || true)" \
  --argjson free "$(df -BG --output=avail /srv/workspace 2>/dev/null | tail -n1 | tr -dc 0-9 | sed 's/^$/0/')" \
  --argjson up "$(cut -d. -f1 /proc/uptime)" --argjson nc "$(svc nextcloud)" --argjson jh "$(svc jupyterhub)" \
  --argjson cs "$(svc code-server)" \
  '{agent_version:$v, mesh_ip:$ip, disk_free_gb:$free, uptime_seconds:$up, services:{nextcloud:$nc,jupyterhub:$jh,"code-server":$cs}}' > "$BODY"
printf 'agora-heartbeat-v1\n%s\n%s\n%s\n%s' "$WS" "$SEQ" "$TS" "$(sha256sum "$BODY" | cut -d' ' -f1)" > "$MSG"
SIG="$(openssl pkeyutl -sign -inkey "$KEY" -rawin -in "$MSG" | base64 -w0)"
curl -fsS --max-time 20 -X POST "$BASE/v1/workspaces/own/$WS/heartbeat" -H 'Content-Type: application/json' \
  -H "X-Agora-Seq: $SEQ" -H "X-Agora-Timestamp: $TS" -H "X-Agora-Signature: $SIG" --data-binary @"$BODY" >/dev/null
