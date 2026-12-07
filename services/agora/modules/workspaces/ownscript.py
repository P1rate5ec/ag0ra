"""Install script for a machine the group already owns. Built from the same templates as rented servers
(`infra/workspace-templates/`): the cloud-init file is rendered in mesh mode and its `write_files` become shell
heredocs. The script contains the one-time enrolment token (valid one hour, single use) and nothing else secret.
It runs on Debian/Ubuntu as root, changes no firewall rules and no disks unless the admin opts in.
"""
from __future__ import annotations

import base64
import gzip
import json
from pathlib import Path

import yaml

from .templates import render_cloud_init, templates_dir

SKIP_PACKAGES = {"ufw", "unattended-upgrades"}  # the group already manages its own machine's firewall and updates
EOF_MARK = "AGORA_EOF_7f3a"


def _heredoc(path: str, perm: str, content: str) -> str:
    if EOF_MARK in content:
        raise ValueError("template content collides with the heredoc marker")
    return (f"install -d -m 0755 \"$(dirname '{path}')\"\ncat > '{path}' <<'{EOF_MARK}'\n{content.rstrip(chr(10))}\n"
            f"{EOF_MARK}\nchmod {perm} '{path}'\n")


def render_install_script(*, workspace_id: str, template: str, hostname: str, node_name: str, recipients: list[str],
                          upload_rules: list[str], encrypted_volume: bool, data_volume_gb: int, agora_url: str,
                          login_server: str, token: str, installs: dict | None = None) -> str:
    from .installs import catalog_url

    rendered = render_cloud_init(
        workspace_id=workspace_id, template=template, hostname=hostname, recipients=recipients,
        upload_rules=upload_rules, data_volume_gb=data_volume_gb, access="mesh", encrypted_volume=encrypted_volume,
        mesh={"login_server": login_server, "node_name": node_name, "manage_firewall": False},
        installs=installs, catalog_url=catalog_url(agora_url))
    doc = yaml.safe_load(rendered)
    pkgs = [p for p in doc.get("packages", []) if p not in SKIP_PACKAGES]
    root: Path = templates_dir()
    # Marks a group's own server: agora-install then offers wall-e (the agent sandbox) but leaves it off.
    own_conf = json.dumps({"agora_url": agora_url.rstrip("/"), "workspace_id": workspace_id, "wall_e": "offered"})
    out = [
        "#!/usr/bin/env bash",
        "# Agora: enrol a machine your group already owns as a workspace. Read this script before you run it.",
        "# It installs packages, writes files under /etc/agora, /opt/agora and /usr/local/sbin, starts Docker services,",
        "# joins your group's private mesh, and reports to Agora with signed heartbeats.",
        "# It does NOT change your firewall, partitions or existing data. Undo with: sudo agora-detach",
        "# The enrolment token below is single-use and expires one hour after it was issued.",
        "set -euo pipefail",
        '[ "$(id -u)" = 0 ] || { echo "run as root (sudo)"; exit 1; }',
        "export DEBIAN_FRONTEND=noninteractive",
        "apt-get update -y",
        f"apt-get install -y {' '.join(pkgs)} curl openssl jq",
        "umask 022",
    ]
    for f in doc.get("write_files", []):
        if f["path"].startswith("/run/agora"):
            continue
        content = f["content"]
        if f.get("encoding") == "gz+b64":  # a shell script has no size limit: write it out readable
            content = gzip.decompress(base64.b64decode(content)).decode()
        out.append(_heredoc(f["path"], f.get("permissions", "0644").strip('"'), content))
    out.append(_heredoc("/usr/local/sbin/agora-heartbeat", "0700", (root / "scripts" / "agora-heartbeat.sh").read_text()))
    out.append(_heredoc("/usr/local/sbin/agora-detach", "0700", (root / "scripts" / "agora-detach.sh").read_text()))
    out.append(_heredoc("/etc/agora/own-server.json", "0644", own_conf))
    out.append(f'''AGORA_URL={json.dumps(agora_url.rstrip("/"))}
WS={json.dumps(workspace_id)}
TOKEN={json.dumps(token)}
install -d -m 0700 /etc/agora /run/agora /var/lib/agora
# 1. machine key: generated here, the private half never leaves this machine
[ -f /etc/agora/machine.key ] || (umask 077; openssl genpkey -algorithm ed25519 -out /etc/agora/machine.key)
PUB="$(openssl pkey -in /etc/agora/machine.key -pubout -outform DER | tail -c 32 | base64 -w0)"
# 2. enrol: prove we hold the key (signature over the hash of the token), receive a one-time mesh key
TH="$(printf '%s' "$TOKEN" | sha256sum | cut -d' ' -f1)"
printf 'agora-enrol-v1\\n%s\\n%s' "$WS" "$TH" > /run/agora/enrol.msg
PROOF="$(openssl pkeyutl -sign -inkey /etc/agora/machine.key -rawin -in /run/agora/enrol.msg | base64 -w0)"
jq -nc --arg t "$TOKEN" --arg k "$PUB" --arg p "$PROOF" '{{token:$t,machine_public_key:$k,proof:$p}}' > /run/agora/enrol.json
curl -fsS -X POST "$AGORA_URL/v1/workspaces/own/$WS/enrol" -H 'Content-Type: application/json' \\
  --data-binary @/run/agora/enrol.json > /run/agora/enrol.resp
jq -r .mesh.auth_key /run/agora/enrol.resp > /run/agora/mesh-authkey
rm -f /run/agora/enrol.msg /run/agora/enrol.json /run/agora/enrol.resp
# 3. mesh, app setup, services, heartbeat timer
/usr/local/sbin/agora-mesh-join
/usr/local/sbin/agora-setup
docker compose -f /opt/agora/docker-compose.yml up -d
cat > /etc/systemd/system/agora-heartbeat.service <<'UNIT'
[Service]
Type=oneshot
ExecStart=/usr/local/sbin/agora-heartbeat
UNIT
cat > /etc/systemd/system/agora-heartbeat.timer <<'UNIT'
[Timer]
OnBootSec=30
OnUnitActiveSec=300
[Install]
WantedBy=timers.target
UNIT
systemctl daemon-reload
systemctl enable --now agora-heartbeat.timer agora-upload-hook.service
/usr/local/sbin/agora-heartbeat || echo "first heartbeat failed; the timer will retry"
''')
    if (installs or {}).get("bundles"):
        out.append("# 4. tool bundles the group picked (agora-install; logged in /var/log/agora-install/)\n"
                   "/usr/local/sbin/agora-install-bootstrap || echo \"tool install did not finish; re-run: "
                   "sudo agora-install-bootstrap\"")
    out.append('echo "Done. Agora marks the workspace active after the first verified heartbeat."\n')
    return "\n".join(out)
