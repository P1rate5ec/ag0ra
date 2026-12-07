#!/usr/bin/env bash
# After a reboot or resume: an admin pastes the passphrase (decrypted on THEIR device) to unlock the volume.
set -euo pipefail
read -r -s -p "Workspace passphrase: " PASS; echo
printf '%s' "$PASS" | cryptsetup open --key-file - /var/lib/agora/data.img workspace
mount /dev/mapper/workspace /srv/workspace
cd /opt/agora && docker compose up -d
