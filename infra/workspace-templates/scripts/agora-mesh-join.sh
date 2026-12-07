#!/usr/bin/env bash
# Joins this machine to the group's private mesh (Headscale or Tailscale-compatible control server).
# Reads /etc/agora/mesh.json {login_server,node_name} and a ONE-TIME, short-lived pre-auth key from
# /run/agora/mesh-authkey (tmpfs). The key is deleted after use. Nothing is exposed on the public internet afterwards:
# the firewall only accepts traffic arriving through the mesh interface.
set -euo pipefail
umask 077
CONF=/etc/agora/mesh.json
KEY_FILE=/run/agora/mesh-authkey
LOGIN="$(jq -r .login_server "$CONF")"
NAME="$(jq -r .node_name "$CONF")"
if ! command -v tailscale >/dev/null; then
  # UNVERIFIED: the vendor install script is fetched over HTTPS. Prefer your distro or your own mirror and set
  # AGORA_TAILSCALE_INSTALL_CMD to it; review the script before running this on a sensitive machine.
  bash -c "${AGORA_TAILSCALE_INSTALL_CMD:-curl -fsSL https://tailscale.com/install.sh | sh}"
fi
systemctl enable --now tailscaled
tailscale up --login-server="$LOGIN" --auth-key="$(cat "$KEY_FILE")" --hostname="$NAME" --accept-dns=false
shred -u "$KEY_FILE" 2>/dev/null || rm -f "$KEY_FILE"
# cloud-init keeps a copy of user-data: best-effort removal (the key is single-use and expires anyway)
find /var/lib/cloud/instances -name 'user-data.txt*' -exec shred -u {} + 2>/dev/null || true
MESH_IP="$(tailscale ip -4 | head -n1)"
mkdir -p /opt/agora
echo "AGORA_MESH_IP=$MESH_IP" > /opt/agora/.env
if command -v ufw >/dev/null && [ "$(jq -r '.manage_firewall // false' "$CONF")" = "true" ]; then
  ufw allow in on tailscale0
fi
echo "joined mesh as $NAME ($MESH_IP)"
