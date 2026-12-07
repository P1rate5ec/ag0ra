#!/usr/bin/env bash
# Export one member's own files, encrypted to THEIR age public key. Run by an admin on the group's server:
#   sudo agora-export <nextcloud-username> <age1...recipient>   -> /srv/keys/export-<user>.tar.gz.age
# Only the member can decrypt it. Agora never receives the export.
set -euo pipefail
USER_NAME="$1"; RECIPIENT="$2"
[[ "$USER_NAME" =~ ^[A-Za-z0-9._-]+$ ]] || { echo "bad user name" >&2; exit 1; }
SRC="/srv/workspace/nextcloud/data/$USER_NAME/files"
[ -d "$SRC" ] || { echo "no files for $USER_NAME" >&2; exit 1; }
tar -C "$SRC" -czf - . | age -r "$RECIPIENT" -o "/srv/keys/export-$USER_NAME.tar.gz.age"
echo "/.well-known/agora-keys/export-$USER_NAME.tar.gz.age"
