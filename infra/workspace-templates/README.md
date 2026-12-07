# Workspace cloud-init templates

Rendered by `services/agora/modules/workspaces/templates.py` (string templates with an `@@{name}` delimiter so
shell `$` is untouched). The output is sent to the hosting provider as user-data, so it **never contains a
secret**: all passwords and the LUKS passphrase are generated on the server by `scripts/agora-setup.sh` and
encrypted to the group admins' X25519 (`age`) public keys. Tests check the rendered YAML parses and has no secrets.

- `base.cloud-init.yaml.tmpl`: packages (Docker, cryptsetup, age, ufw, unattended-upgrades, mat2, ClamAV when
  chosen), firewall (22/80/443 only), automatic security updates, LUKS2 data volume, Caddy (automatic TLS) and
  the docker compose stack.
- `services/*.yml`: compose fragments. Templates: `files` (Nextcloud), `notebooks` (JupyterHub), `code`
  (code-server), `mix` (all three), labs: `lab-datascience` (Jupyter Python+R + Nextcloud), `lab-latex`
  (code-server + TeX Live), `lab-git` (Forgejo).
- `scripts/`: `agora-setup` (first boot), `agora-unlock` (after reboot/resume), `agora-upload-hook` (group
  rules: ClamAV, mat2, best-effort redaction; runs on the server only), `agora-set-rules`, `agora-export`.

**Unverified:** every image tag and package version (marked in the files); none of this has been booted on a real
VM. The Caddy hostnames need DNS records that Agora does not create yet. A human must test on a throwaway VM.

**Mesh mode (default for rented servers) and own servers.** `render_cloud_init(access="mesh", mesh={...})` closes public 80/443,
binds the stack to the mesh address and serves plain http inside the WireGuard tunnel (`agora-mesh-join`, one-time key in
`/run/agora/mesh-authkey`, the only secret in user-data, single use and short lived). `access="public"` keeps Caddy TLS.
`agora-setup` honours `encrypted_volume=false` for machines whose disks the group manages. `agora-heartbeat` (signed
heartbeat) and `agora-detach` are used by the own-server install script (`ownscript.py`).
