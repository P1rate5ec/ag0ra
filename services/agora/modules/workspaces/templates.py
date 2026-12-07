"""Render cloud-init user-data for a workspace from `infra/workspace-templates/`.

Uses `string.Template` with an `@@{name}` delimiter (shell `$` stays untouched). The output contains
only public information: template choice, upload rules, admins' PUBLIC keys and the hostname.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from string import Template

import yaml

UPLOAD_RULES = ("malware_scan", "strip_metadata", "redact_personal_data")

# template id -> (label, compose fragments, subdomain per service)
TEMPLATES: dict[str, dict] = {
    "files": {"label": "Files (Nextcloud)", "services": ["nextcloud"]},
    "notebooks": {"label": "Notebooks (JupyterHub)", "services": ["jupyterhub"]},
    "code": {"label": "Code (code-server)", "services": ["code-server"]},
    "mix": {"label": "Files + notebooks + code", "services": ["nextcloud", "jupyterhub", "code-server"]},
    "lab-datascience": {"label": "Lab: data science (Python and R)", "services": ["datascience", "nextcloud"]},
    "lab-latex": {"label": "Lab: LaTeX writing", "services": ["latex"]},
    "lab-git": {"label": "Lab: private Git server (Forgejo)", "services": ["forgejo"]},
    "lab-bioinformatics": {"label": "Lab: bioinformatics (Jupyter + reference data)", "services": ["bioinformatics", "nextcloud"]},
    "lab-gpu-ml": {"label": "Lab: GPU machine learning (needs a GPU server)", "services": ["gpu-ml"]},
}
# compose service name -> (subdomain, internal port)
_ROUTES = {"nextcloud": ("files", 80), "jupyterhub": ("notebooks", 8000), "datascience": ("notebooks", 8888),
           "bioinformatics": ("notebooks", 8888), "gpu-ml": ("notebooks", 8888),
           "code-server": ("code", 8080), "forgejo": ("git", 3000)}


class _AtTemplate(Template):
    delimiter = "@@"


def templates_dir() -> Path:
    env = os.environ.get("AGORA_WORKSPACE_TEMPLATES_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[4] / "infra" / "workspace-templates"


def _indent(text: str, spaces: int) -> str:
    pad = " " * spaces
    return "\n".join(pad + line if line.strip() else "" for line in text.rstrip("\n").split("\n"))


def _compose(services: list[str], hostname: str, mesh: bool = False) -> dict:
    root = templates_dir() / "services"
    merged: dict = {}
    for name in services:
        text = (root / f"{name}.yml").read_text()
        merged.update(yaml.safe_load(_AtTemplate(text).safe_substitute(hostname=hostname)) or {})
    merged["caddy"] = {
        "image": "caddy:2",  # UNVERIFIED: pin a checked 2.x tag
        "restart": "unless-stopped",
        # mesh mode: bind to the mesh address only (Docker would otherwise bypass the ufw rules);
        # /opt/agora/.env with AGORA_MESH_IP is written by agora-mesh-join.
        "ports": ["${AGORA_MESH_IP}:80:80", "${AGORA_MESH_IP}:443:443"] if mesh else ["80:80", "443:443"],
        "volumes": ["/opt/agora/Caddyfile:/etc/caddy/Caddyfile:ro", "/srv/keys:/srv/keys:ro",
                    "/srv/workspace/caddy:/data"],
    }
    return {"services": merged}


def _caddyfile(services: list[str], hostname: str, mesh: bool = False) -> str:
    # mesh mode: plain http inside the WireGuard tunnel (no public name, so no public certificate).
    scheme = "http://" if mesh else ""
    lines = ["{", "  auto_https off", "}"] if mesh else []
    lines += [f"{scheme}{hostname} {{", "  handle_path /.well-known/agora-keys/* {", "    root * /srv/keys",
             "    file_server", "  }", "  respond \"Agora group workspace\" 200", "}"]
    seen: set[str] = set()
    for svc in services:
        target = "code-server" if svc == "latex" else svc
        if target not in _ROUTES:
            continue
        sub, port = _ROUTES[target]
        if sub in seen:
            continue
        seen.add(sub)
        lines += [f"{scheme}{sub}.{hostname} {{", f"  reverse_proxy {target}:{port}", "}"]
    return "\n".join(lines)


def render_cloud_init(
    *, workspace_id: str, template: str, hostname: str, recipients: list[str], upload_rules: list[str],
    data_volume_gb: int = 20, access: str = "public", mesh: dict | None = None, encrypted_volume: bool = True,
    installs: dict | None = None, catalog_url: str = "",
) -> str:
    """`installs`: a selection from `installs.validate()` (fields, bundles, tools, with_optional, tiers);
    `catalog_url`: where the server downloads agora-install's catalogue (pinned by SHA-256)."""
    if template not in TEMPLATES:
        raise ValueError(f"unknown template {template}")
    if not recipients:
        raise ValueError("at least one admin public key is required")
    bad = [r for r in upload_rules if r not in UPLOAD_RULES]
    if bad:
        raise ValueError(f"unknown upload rules: {bad}")
    if access not in ("public", "mesh"):
        raise ValueError("access must be public or mesh")
    if access == "mesh" and not mesh:
        raise ValueError("mesh access needs mesh settings")
    is_mesh = access == "mesh"
    services = TEMPLATES[template]["services"]
    root = templates_dir()
    scripts = {n: (root / "scripts" / f"agora-{n}.sh").read_text() for n in ("setup", "unlock", "set-rules",
                                                                             "upload-hook", "export")}
    extra = ["  - mat2"]
    if "malware_scan" in upload_rules:
        extra += ["  - clamav-daemon", "  - clamav-freshclam"]
    if template == "lab-latex":
        extra += ["  - latexmk"]
    if (installs or {}).get("bundles"):
        extra += ["  - curl"]  # agora-install-bootstrap downloads the catalogue
    ws_json = json.dumps({"workspace_id": workspace_id, "template": template, "hostname": hostname,
                          "data_volume_gb": data_volume_gb,
                          "encrypted_volume": encrypted_volume, "access": access,
                          "fields": list((installs or {}).get("fields") or [])})
    install_files, install_cmds = _install_parts(installs or {}, catalog_url)
    values = {
        "template": template,
        "short_name": "ws-" + workspace_id[:12],
        "extra_packages": "\n".join(extra),
        "workspace_json": ws_json,
        "recipients": _indent("\n".join(recipients), 6),
        "rules_json": rules_config(upload_rules),
        "caddyfile": _indent(_caddyfile(services, hostname, is_mesh), 6),
        "compose": _indent(yaml.safe_dump(_compose(services, hostname, is_mesh), sort_keys=False), 6),
        "mesh_files": _mesh_files(root, mesh) if is_mesh else "",
        "firewall_cmds": ('  - [ufw, allow, "22/tcp"]' if is_mesh else
                          '  - [ufw, allow, "22/tcp"]\n  - [ufw, allow, "80/tcp"]\n  - [ufw, allow, "443/tcp"]'),
        "mesh_cmds": "  - [/usr/local/sbin/agora-mesh-join]" if is_mesh else "",
        "install_files": install_files,
        "install_cmds": install_cmds,
        "setup_script": _indent(scripts["setup"], 6),
        "unlock_script": _indent(scripts["unlock"], 6),
        "set_rules_script": _indent(scripts["set-rules"], 6),
        "upload_hook_script": _indent(scripts["upload-hook"], 6),
        "export_script": _indent(scripts["export"], 6),
    }
    base = (root / "base.cloud-init.yaml.tmpl").read_text()
    return _AtTemplate(base).substitute(values)


def _install_parts(sel: dict, catalog_url: str) -> tuple[str, str]:
    """write_files entries for agora-install (gzip+base64: the scripts are ~35 KB, ~17 KB this way) and the runcmd
    line that installs the chosen bundles. The catalogue itself is downloaded at boot (see installs.py)."""
    from . import installs

    if not installs.available():
        if sel.get("bundles"):
            raise ValueError("tool bundles were chosen but the agora-install catalogue is missing")
        return "", ""
    out = []
    for path, perm, data in installs.script_files():
        out.append(f'  - path: {path}\n    permissions: "{perm}"\n    encoding: gz+b64\n'
                   f"    content: {installs.gz_b64(data)}")
    boot = (templates_dir() / "scripts" / "agora-install-bootstrap.sh").read_text()
    out.append(f'  - path: /usr/local/sbin/agora-install-bootstrap\n    permissions: "0700"\n    content: |\n'
               f"{_indent(boot, 6)}")
    conf = installs.server_conf(sel, catalog_url)
    out.append(f'  - path: {installs.INSTALLS_CONF}\n    permissions: "0644"\n    content: |\n{_indent(conf, 6)}')
    cmds = ""
    if sel.get("bundles"):
        # In the background: the workspace comes up first; installing can take a long while (logged by agora-install
        # in /var/log/agora-install/, progress with `journalctl -u agora-install-bootstrap`).
        cmds = ("  - [systemd-run, --unit=agora-install-bootstrap, --no-block, --property=Type=oneshot, "
                "/usr/local/sbin/agora-install-bootstrap]")
    return "\n".join(out), cmds


def rules_config(upload_rules: list[str]) -> str:
    """The upload-rules file the server reads (`/etc/agora/upload-rules.json`)."""
    return json.dumps({"version": 1, "rules": sorted(set(upload_rules))})


def _mesh_files(root: Path, mesh: dict) -> str:
    """write_files entries for mesh mode. The one-time pre-auth key (if given) is the ONLY secret in user-data: it is
    single-use, expires in minutes and is only valid for this group's server tag. Own-server installs pass no key
    here: the script receives it from Agora at enrolment instead."""
    conf = json.dumps({"login_server": mesh["login_server"], "node_name": mesh["node_name"],
                       "manage_firewall": bool(mesh.get("manage_firewall", True))})
    script = (root / "scripts" / "agora-mesh-join.sh").read_text()
    entries = [("/etc/agora/mesh.json", "0644", conf), ("/usr/local/sbin/agora-mesh-join", "0700", script)]
    if mesh.get("auth_key"):
        entries.append(("/run/agora/mesh-authkey", "0600", mesh["auth_key"]))
    out = []
    for path, perm, content in entries:
        out.append(f'  - path: {path}\n    permissions: "{perm}"\n    content: |\n{_indent(content, 6)}')
    return "\n".join(out)
