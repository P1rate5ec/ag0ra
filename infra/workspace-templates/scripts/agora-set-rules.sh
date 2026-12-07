#!/usr/bin/env bash
# An admin applies new upload rules after the group votes: paste the JSON shown in the Agora app.
set -euo pipefail
NEW=$(mktemp); cat > "$NEW"
jq -e '.rules | type == "array"' "$NEW" >/dev/null
install -m 0644 "$NEW" /etc/agora/upload-rules.json && rm -f "$NEW"
if jq -e '.rules | index("malware_scan")' /etc/agora/upload-rules.json >/dev/null && ! command -v clamdscan >/dev/null; then
  apt-get install -y clamav-daemon clamav-freshclam
fi
systemctl restart agora-upload-hook
