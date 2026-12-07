# Runtimes, sandboxes, notebooks, data and writing tools: notes for `agora-install`

Researched 2026-12-06. This goes with `runtimes.yaml` (97 entries; 55 marked `verified: true`).

Where the versions came from:
- Ubuntu noble `Packages.xz` indexes downloaded from archive.ubuntu.com: noble, noble-updates and noble-security, main and universe.
- Docker's own noble `Packages` index.
- PyPI and the npm registry.
- Docker Hub and ghcr.io tag lists.

Limits of this pass:
- The GitHub API, codeberg.org, quarto.org, the CRAN mirrors, pkgs.tailscale.com and other vendor key hosts were blocked from the research sandbox.
- The shared web-fetch budget ran out partway through.
- Every fact taken from memory is marked `verified: false` or noted "from memory".

## Recommended base bundle (on top of the existing docker.io + Caddy + Nextcloud + JupyterHub + code-server)

**Install by default (small, apt-signed, low risk)**
- `unattended-upgrades` + `needrestart`. Both are already on Ubuntu Server; agora-install should only enforce the config.
- `apparmor-utils`, `auditd`, `lynis`.
- `fail2ban` with `backend = systemd`. On a workspace reached only over the tailnet, this is optional.
- `uv`, pinned binary with a sha256 sidecar. agora-install needs it for the `uv-tool` and `uv-pip` methods.
- `git`, `sqlite3`, `pandoc` from noble, `restic` from noble.
- `gvisor` (runsc). It is the default sandbox for code run by AI agents and needs no KVM, so it works on every VPS.
- `trivy` (pinned, never 0.69.4 to 0.69.6) and `syft`. Use them to scan and SBOM each bundle image before it starts. Store the SBOM in the audit log.

**Offer as opt-in bundles, by field**
- Data/stats:
  - duckdb, polars, datasette.
  - R via the CRAN apt repo + r2u (tidyverse in seconds) + RStudio Server (AGPL).
  - Quarto, marimo, jupyter-collaboration.
- Writing:
  - `texlive-common`, about 2 GB. Avoid `texlive-full`: 8.0 GB and 742 packages with recommends, computed from noble's index, and frozen at TL2023.
  - Or TinyTeX per user.
  - Typst, Quarto, mystmd / Jupyter Book 2, Hugo, Zotero translation server.
  - Overleaf CE only for groups whose members fully trust each other.
- Sciences/HPC: pixi or micromamba (conda-forge only), Apptainer, Spack (heavy), juliaup + Pluto.
- Collaboration: Forgejo (+ Woodpecker or Forgejo Actions), Garage S3, Vaultwarden, Uptime Kuma, Syncthing.
- BI: Metabase or Superset or Grafana (choose one per group). Redash is revived but niche.

**Don't install**
- MinIO: archived, see below.
- openvscode-server: no release since 2025-10.
- VS Code tunnels, centrally: Microsoft licence, a Microsoft or GitHub account per member, and it bypasses workspace auth.
- noble's old builds: `jupyterhub` 3.0; `jupyter-notebook` 6.4; `nodejs` 18; `runsc` 2023 snapshot; `hugo` 0.123; `crowdsec` 1.4.6, if CrowdSec is wanted at all.

## Docker: keep docker.io or switch to docker-ce?

- noble-updates now carries **docker.io 29.1.3** and **docker-compose-v2 2.40.3**. That is close enough to upstream (docker-ce 29.9.3, compose plugin 5.8.1).
- Recommendation: **keep Ubuntu docker.io** in the base. It is signed by Ubuntu, covered by unattended-upgrades and has one fewer third-party key.
- Offer `docker-ce` only when a group needs:
  - rootless Docker (`docker-ce-rootless-extras` ships `dockerd-rootless-setuptool.sh`), or
  - the newest compose/buildx.
- Switching packages conflicts: stop the stacks, remove docker.io, docker-compose-v2, docker-buildx and containerd/runc, then install. `/var/lib/docker` is kept.
- Docker key fingerprint `9DC8 5822 9FC7 DD38 854A E2D8 8D81 803C 0EBF CD88`. I checked it by downloading the key.
- Docker's docs now write a deb822 `/etc/apt/sources.list.d/docker.sources`.
- Docker's repo also ships `docker-model-plugin`, `docker-sbx` and `cagent`. Do not pull them in.
- Ubuntu 24.04 sets `kernel.apparmor_restrict_unprivileged_userns=1`. Rootless Docker, Podman and Apptainer need AppArmor profiles for rootlesskit and friends. Test this before offering rootless bundles.
- Published Docker ports bypass ufw. Bind to 127.0.0.1 behind Caddy or filter in `DOCKER-USER`.

## Nested virtualisation caveats

- Needs `/dev/kvm`: KVM/libvirt, Incus VMs (Incus *containers* do not), Multipass, Firecracker, Kata Containers.
- Before offering these bundles, agora-install should run `test -c /dev/kvm && grep -Eqc 'vmx|svm' /proc/cpuinfo` (or `kvm-ok`). If that fails, hide them. QEMU falls back to TCG, which is 10 to 50 times slower.
- Vultr: I could not confirm which Cloud Compute plans expose VMX/SVM. Vultr's docs say only that Bare Metal has "no virtualization layer", so you can run your own hypervisor there. Treat **Bare Metal as the only Vultr option known to support KVM**, and probe VPS plans at runtime instead of hard-coding a list. This is a NEEDS_HUMAN item: ask Vultr support, or test one instance of each plan family (Regular, High Frequency, High Performance, Optimized).
- For agent sandboxes on ordinary VPS plans, use **gVisor**: ptrace/systrap platform, no KVM. Fall back to rootless Podman or Docker with a seccomp profile.
- On groups' own servers joined over Tailscale, KVM is usually available. Firecracker and Kata become options there.

## Licence warnings (what a group must know)

- **Anaconda `defaults` channel.** Anaconda's ToS makes repo.anaconda.com channels (`defaults`: main/r/msys2), Anaconda Distribution and Miniconda paid for organisations with **more than 200 employees or contractors, including affiliates**. Exemptions: individual non-commercial use, eligible academic institutions (under an Academic EULA) and eligible non-profit/research organisations. HPC/cluster-style use can need extra payment regardless. conda itself and the **conda-forge and bioconda channels are free**. Policy: install only Miniforge, micromamba or pixi. agora-install should fail any `.condarc` or `pixi.toml` that lists `defaults` or `repo.anaconda.com`.
- **MinIO is gone as open source infrastructure.** Console/admin features were removed from the community edition in May/June 2025. Binaries and Docker images stopped in October 2025. Maintenance mode was announced in December 2025. The repo was archived in 2026. `minio/minio` on Docker Hub now returns "object not found". Use **Garage** (AGPL-3.0, v2.6.0) instead, or SeaweedFS.
- **Network copyleft (AGPL-3.0), flagged `copyleft-network`:**
  - Grafana, Metabase OSS, RStudio Server OSS, Overleaf CE, LXD, Garage, Vaultwarden, Zotero (+ translation server), JASP, jamovi.
  - Unmodified internal use is fine. If Agora *modifies* and serves them, it must publish the source.
  - Keep agora-install to stock images plus config.
- **Source-available, flagged `source-available`:**
  - Positron (Elastic License 2.0): free to use, but no "hosted or managed service" for third parties. Agora must not offer Positron as a hosted product without Posit's agreement. Member-driven Remote-SSH use is fine.
  - TimescaleDB: community features are under the Timescale License, which bans DBaaS. Use the `-oss` tags for Apache-only.
  - dbt Fusion (ELv2), as distinct from dbt Core (Apache-2.0).
- **Proprietary, flagged `proprietary-free`:** VS Code Server and tunnels. The Microsoft extension marketplace can't be used from code-server or openvscode-server, which use Open VSX.
- Paid add-ons that groups may assume are free: Overleaf Server Pro (SSO, sandboxed compiles); Metabase SSO; Ghost bulk email (Mailgun); Borg remote targets; Tailscale's hosted control plane (Headscale avoids it).
- **Gitea numbering:** Docker Hub tags jumped from 1.27.x to 28.x (28.4.0 on 2026-11-15). Check release notes before pinning.

## Security notes worth wiring into agora-install

- **Trivy supply-chain incident, CVE-2026-33634, March 2026.** On 2026-03-19, malicious **v0.69.4** was published to GitHub, the deb/rpm repos, get.trivy.dev and the registries. On 2026-03-22, Docker Hub also got malicious **0.69.5 and 0.69.6** images. trivy-action and setup-trivy tags were force-pushed. Pin by digest, block those versions and keep scanners off hosts that hold secrets.
- **cosign keyless signing** writes the signer's identity to the public Rekor log. Private groups should use keys.
- **CrowdSec** shares attacker IPs and metadata with its Central API by default. That is a privacy disclosure; opt-in only.
- **Phone-home defaults to turn off in bundle configs:** Grafana: `GF_ANALYTICS_*`; Metabase: `MB_ANON_TRACKING_ENABLED=false`; Superset: `SCARF_ANALYTICS=false`; dbt: `DBT_SEND_ANONYMOUS_USAGE_STATS=false`; Great Expectations: `GX_ANALYTICS_ENABLED=false`; TimescaleDB: `timescaledb.telemetry_level=off`; Observable Framework: `OBSERVABLE_TELEMETRY_DISABLE=true`; Tailscale: `TS_NO_LOGS_NO_SUPPORT=true`; code-server: `--disable-telemetry --disable-update-check`; Ubuntu motd-news and Pro apt news; Julia Pkg: `telemetry.toml`; Syncthing: global discovery and relays, when running on the tailnet; Vaultwarden: icon fetching.
- **Open-signup defaults to close:** Label Studio, Vaultwarden, Overleaf, Superset (admin/admin in the examples), Metabase. agora-install must generate credentials and wire Caddy forward-auth to Keycloak.
- **Shared code execution:** Overleaf CE compiles, Forgejo/Woodpecker runners and notebook servers all run arbitrary code. Run CI runners under gVisor or in a separate VM, and never mount the host Docker socket into member-facing containers.

## Update strategy observations

Signed apt repos with a stable key (agora-install can pin the fingerprint and let unattended-upgrades handle them):

| Repo | Key fingerprint status |
|---|---|
| Ubuntu noble | Verified |
| Docker | Verified |
| Zabbly/Incus | Verified from README |
| gVisor | **No fingerprint published**: pin it on first use |
| Tailscale | From memory |
| Trivy | Not published |
| CRAN | From memory |
| r2u | Not checked |
| PGDG | From memory |
| mise | Not checked |
| Grafana | Not checked |
| Syncthing (stable-v2) | Not checked |
| CrowdSec (packagecloud, via script) | Not checked |

**Release binaries with checksums** (agora-install downloads a pinned URL, checks the sha256 against the release's checksum file and records it): uv: sha256 sidecar + GitHub attestations; pixi, micromamba, Miniforge (`.sha256`); duckdb, typst; hugo (`checksums.txt`); headscale, grype/syft (cosign-signed checksums); nerdctl (SHA256SUMS + signature); apptainer .deb, code-server .deb, quarto .deb, RStudio Server .deb (Posit publishes sha256 on the download page); Firecracker, Kata.

**curl | sh installers only (or preferred upstream):** k3s (`get.k3s.io`, pin `INSTALL_K3S_VERSION`); rustup (noble has a `rustup` apt package: prefer it); nvm, juliaup, TinyTeX; the Nix upstream installer (noble has `nix-bin` 2.18: older but signed); CrowdSec repo setup; mise.run (apt repo exists); Miniforge `.sh` (checksum available).

For these, agora-install should vendor or pin a specific script version, verify its hash and log the exact command.

**Snap-only:** LXD and Multipass. Snaps auto-refresh outside agora-install's audit trail. Use `snap refresh --hold` or a refresh window, or prefer Incus (apt).

**Docker images:** pin `image:tag`, and better, `@sha256:` digests, since tags can be re-pushed (Trivy shows why). Update via a reviewed catalogue bump rather than `:latest` or Watchtower. Upstreams with no recent tags: openvscode-server (2025-10); zotero/translation-server (2025-01); minio (deleted).

**Per-user tools:** marimo, jupyter-book, dbt, datasette and label-studio install as `uv tool install <pkg>==<ver>`, so they are idempotent and easy to upgrade. Node tools (mystmd, Observable Framework) use npm with exact versions under fnm.

**Ubuntu universe caveat:** docker.io, podman, pandoc, texlive, restic and syncthing live in universe. Security fixes there are best-effort during standard support, and Ubuntu Pro (free for up to 5 machines personally, paid for organisations) extends coverage. That is worth a line in NEEDS_HUMAN for Agora-rented VPSes.

## Open items for a human
- Vultr: which plans expose nested virtualisation (VMX/SVM)?
- Confirm these fingerprints on first fetch: Tailscale, CRAN, PGDG, gVisor, Trivy, mise, r2u.
- Confirm the current Quarto stable (PyPI wrapper shows 1.11.9), the RStudio Server stable build (2026.04 line seen) and the Forgejo LTS version.
- Positron: Posit's position on Agora orchestrating Positron for groups (ELv2 hosted-service clause).
- Anaconda: if any group belongs to a >200-person for-profit organisation, block `defaults` (already the policy).
