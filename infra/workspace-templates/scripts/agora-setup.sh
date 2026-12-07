#!/usr/bin/env bash
# Runs ONCE on the group's server at first boot. Generates every secret HERE, on the server.
# Secrets are encrypted to the group admins' X25519 (age) public keys; plaintext never leaves this machine
# and is never sent to Agora or to the hosting provider's API.
set -euo pipefail
umask 077
DATA_IMG=/var/lib/agora/data.img
MOUNT=/srv/workspace
SIZE_GB="$(jq -r .data_volume_gb /etc/agora/workspace.json)"
mkdir -p /var/lib/agora /srv/keys "$MOUNT"

ENCRYPTED="$(jq -r '.encrypted_volume // true' /etc/agora/workspace.json)"
PASS_FILE=/run/agora/luks.pass
mkdir -p /run/agora
if [ "$ENCRYPTED" = "true" ]; then
# 1. Disk-encryption passphrase, generated locally, kept only in RAM (tmpfs) while we set up.
openssl rand -base64 48 > "$PASS_FILE"

# 2. LUKS2-encrypted data volume (file-backed, so it works on any VPS plan).
fallocate -l "${SIZE_GB}G" "$DATA_IMG"
cryptsetup luksFormat --type luks2 --batch-mode --key-file "$PASS_FILE" "$DATA_IMG"
cryptsetup open --key-file "$PASS_FILE" "$DATA_IMG" workspace
mkfs.ext4 -q /dev/mapper/workspace
mount /dev/mapper/workspace "$MOUNT"
else
# Own server whose group already manages its disks: data stays on the existing filesystem at $MOUNT.
: > "$PASS_FILE"
fi
mkdir -p "$MOUNT/secrets" "$MOUNT/incoming"

# 3. Admin credentials for each app, generated locally, stored only on the encrypted volume.
gen() { openssl rand -base64 24 | tr -d '/+=' ; }
cat > "$MOUNT/secrets/nextcloud.env" <<ENV
POSTGRES_DB=nextcloud
POSTGRES_USER=nextcloud
POSTGRES_PASSWORD=$(gen)
NEXTCLOUD_ADMIN_USER=groupadmin
NEXTCLOUD_ADMIN_PASSWORD=$(gen)
ENV
echo "PASSWORD=$(gen)" > "$MOUNT/secrets/code-server.env"
echo "JUPYTERHUB_ADMIN_PASSWORD=$(gen)" > "$MOUNT/secrets/jupyterhub.env"
echo "FORGEJO__security__SECRET_KEY=$(gen)" > "$MOUNT/secrets/forgejo.env"

# 4. Recovery bundle = passphrase + credentials, encrypted to every registered admin key with age.
#    Served (encrypted) at https://<host>/.well-known/agora-keys/bundle.age for admins to download.
BUNDLE=$(mktemp)
{ [ "$ENCRYPTED" = "true" ] && echo "luks_passphrase=$(cat "$PASS_FILE")"; cat "$MOUNT"/secrets/*.env; } > "$BUNDLE"
age -R /etc/agora/recipients.txt -o /srv/keys/bundle.age "$BUNDLE"
shred -u "$BUNDLE"
# The passphrase stays in RAM only; after a reboot an admin unlocks with `agora-unlock`.
shred -u "$PASS_FILE"
touch /var/lib/agora/setup-done
