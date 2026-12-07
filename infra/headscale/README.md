# Headscale for Agora group meshes

Agora groups reach their workspace servers (rented or their own) over a private WireGuard mesh, so nothing has to be
exposed on the public internet. This folder is a self-hosted [Headscale](https://github.com/juanfont/headscale)
control server. The same version (v0.29.7, Docker Hub copy) ran in the throwaway harness on 2026-12-06 with a real
Tailscale client and Agora's client code (`scripts/live_workspaces.sh`, harness config `infra/live-local/ws/`); this
production `config.yaml` passes `headscale configtest` on v0.29.7 but has not served a real network.

Files: `docker-compose.headscale.yml` (service snippet, pinned `v0.29.7`), `config.yaml`, `acl.example.json`
(generated shape, checked by a test against `mesh.build_acl`).

## How it fits
- Agora (`services/agora/modules/workspaces/mesh.py`, `HeadscaleProvider`) calls the Headscale REST API with an API key
  (`headscale apikeys create`, 90 days default): create a user `g-<group>` per group, mint single-use pre-auth keys with
  expiry and tags, list and expire nodes, push the generated policy.
- Member devices: a member asks Agora for a key (15 minutes, single use, shown once, never stored by Agora), runs
  `tailscale up --login-server=... --auth-key=...`. Leaving the group expires their nodes and keys.
- Servers: the install script (own server) or cloud-init (rented) joins with a 30 to 60 minute single-use key tagged
  `tag:s-<group>`. Rented servers are mesh-only by default (`AGORA_WORKSPACES_ACCESS=public` gives public Caddy TLS).
- Isolation: devices carry `tag:g-<group>`, the server `tag:s-<group>`; the policy only allows traffic inside one group's
  two tags and is default deny, so groups cannot reach each other (tested with a policy evaluator).
- Environment: `AGORA_MESH_PROVIDER=headscale`, `AGORA_HEADSCALE_URL` (API base), `AGORA_HEADSCALE_API_KEY`,
  `AGORA_HEADSCALE_PUBLIC_URL` (what clients log in to), `AGORA_MESH_DOMAIN`, and `AGORA_WORKSPACES_ENABLE_REAL_PROVIDER=1`.

## What the control server can and cannot see
It **coordinates**: node public keys, node names and tags, IP addresses and endpoints, which user owns a node, when
nodes were last seen, and the policy. Traffic between nodes is **end-to-end WireGuard** and never passes through
Headscale. If a peer cannot be reached directly, a DERP relay forwards packets that are already encrypted to the
destination, so the relay sees only who talks to whom and how much. Our `config.yaml` empties the DERP URL list, so
Tailscale Inc's public relays are not used; run your own relay or accept direct connections only.

**Whoever operates the control server can add nodes to a group's network** (register a node or mint a key, then edit the
policy to let it in), and so can anyone holding the Agora API key. A node added that way could then talk to the group's
server on the allowed ports. So the control server is a trusted part of the system. It does not see file contents, but
it can widen who may connect to the server's login prompts and web apps. Application-level logins (Nextcloud,
JupyterHub, code-server passwords generated on the server, SSH keys) remain the second barrier, and the data volume
stays encrypted with keys the group holds.

Mitigations:
- Tailscale's "tailnet lock" (nodes must be signed by trusted nodes before others accept them) would remove that power.
  **Headscale's documentation I could reach (policy and API pages, v0.29.7 release notes) does not mention tailnet lock;
  treat it as not supported (UNVERIFIED) and do not promise it.** Groups that need it should run their own tailnet
  (`TailscaleProvider`, Agora has no keys) or their own Headscale.
- Agora lists nodes per group and records every key and device event in the workspace audit trail; show members the node
  list and alert on unknown nodes (reconcile job: not built yet).
- Keys are single use and short lived; policy is generated from the database only; the API key is held by the backend only.
- Operate Headscale separately from the main app, with few people having shell access; back up and encrypt its volume.
- Own-server groups under institutional rules can run the mesh on their own control server (set their own `server_url`).

## DERP notes
Headscale can run an embedded DERP relay (`derp.server.enabled: true`, public IP, UDP 3478 and HTTPS) so no third party
relays traffic. Without any relay, two nodes behind strict NATs cannot connect. Decide before launch: embedded relay on the
Headscale host (simplest), or a separate relay host near users. Region maps and latency are not tuned here.

## Needs a human
Listed in `docs/NEEDS_HUMAN.md`: who operates Headscale, the domain and TLS, Keycloak OIDC client `headscale`, backups, the
API key, verifying every UNVERIFIED item here against the pinned version's `config-example.yaml` and `/swagger`.

## Verified live (2026-12-06, v0.29.7 in the harness)
REST API paths and bodies used by `services/agora/modules/workspaces/headscale.py` (see its docstring), policy push
with `policy.mode: database` and `mesh.build_acl` output (classic `acls`, `name@` owners: accepted), tagged pre-auth key
registration by Tailscale v1.104.7, node expire (client goes to NeedsLogin) and delete, `headscale health` subcommand,
`GET /health`. Learned: an empty DERP map stops Headscale from starting (production config now enables the embedded
relay), `ephemeral_node_inactivity_timeout` moved to `node.ephemeral.inactivity_timeout`, tagged nodes are owned by the
built-in `tagged-devices` user, and **`tagOwners` does not limit what an API-key holder can mint** (a key with a tag no
rule owns registered fine), so the API key is as powerful as shell access to Headscale. Not tested: OIDC device login,
DERP relaying across NATs, TLS, tailnet lock (still treat as unsupported), ACL enforcement between two live nodes.

## Verified vs not (2026-12-05, before the harness)
Verified from Headscale docs/release notes: `Authorization: Bearer` API keys, `/api/v1`, `GET /api/v1/user?name=`,
`POST /api/v1/node/{id}/expire`, `name@` user form in policies, `tag:` names, the v0.29.7 security fixes (needs Tailscale
client 1.104.4 or newer), minimum client 1.80.0, re-registering an expired tagged node needs a valid pre-auth key.
Not verified: pre-auth key endpoints and fields, node list shape, policy endpoint body, `policy.mode`, `tagOwners` rules
for tags created by pre-auth keys, classic `acls` still accepted on this version, health subcommand, Docker image path.
