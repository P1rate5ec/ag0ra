#!/usr/bin/env bash
# Applies the GROUP'S upload rules to each new file. Runs on the group's server; Agora scans nothing.
# Rules come from /etc/agora/upload-rules.json (set by the group, changed by vote, applied by an admin).
set -uo pipefail
RULES=/etc/agora/upload-rules.json
QUARANTINE=/srv/workspace/.quarantine
mkdir -p "$QUARANTINE"
rule() { jq -r --arg r "$1" '.rules | index($r) != null' "$RULES"; }
inotifywait -m -r -e close_write -e moved_to --format '%w%f' /srv/workspace/incoming /srv/workspace/nextcloud/data 2>/dev/null |
while read -r f; do
  [ -f "$f" ] || continue
  if [ "$(rule malware_scan)" = "true" ]; then
    if ! clamdscan --fdpass --no-summary "$f" >/dev/null 2>&1; then
      mv "$f" "$QUARANTINE/" && logger -t agora-upload "quarantined one file (malware rule)"; continue
    fi
  fi
  if [ "$(rule strip_metadata)" = "true" ]; then
    mat2 --inplace "$f" >/dev/null 2>&1 || true   # location data, author names, etc.
  fi
  if [ "$(rule redact_personal_data)" = "true" ]; then
    case "$f" in *.txt|*.md|*.csv|*.tsv|*.json)
      # Best-effort: e-mail addresses and phone-like numbers only. Not a guarantee of anonymisation.
      sed -i -E 's/[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/[email redacted]/g; s/\+?[0-9][0-9 ()-]{7,}[0-9]/[number redacted]/g' "$f" ;;
    esac
  fi
done
