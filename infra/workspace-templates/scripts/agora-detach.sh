#!/usr/bin/env bash
# Run on YOUR machine after detaching from Agora. Stops the Agora helper services and leaves the mesh.
# It NEVER deletes your data: /srv/workspace, the Docker volumes and every file stay exactly where they are.
set -euo pipefail
systemctl disable --now agora-heartbeat.timer agora-upload-hook 2>/dev/null || true
tailscale logout 2>/dev/null || true
rm -f /etc/agora/machine.key /etc/agora/own-server.json
echo "Detached. Data under /srv/workspace was not touched. Stop the app containers yourself if you no longer want them:"
echo "  docker compose -f /opt/agora/docker-compose.yml down   # (does not remove volumes)"
