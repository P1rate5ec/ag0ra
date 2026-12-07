# Agent tools for Agora workspaces: notes (researched 2026-12-06)

Catalogue: `agents.yaml` (64 entries: 26 agent CLIs, 17 harnesses, 8 sandboxes, 13 MCP tools).
Sources: official READMEs (raw GitHub), live npm/PyPI/Docker Hub metadata, official docs pages.
Nothing was installed. `verified: true` = install command read on an official page/README today.
Caveat: the shared web-fetch budget ran out partway through, so a few proprietary tools (Factory droid,
Kiro on Linux, Docker Sandboxes, Copilot/Codex telemetry keys) are marked `verified: false`.

## 1. What "herdr" and "orca" are

### herdr: found, and clearly an agent tool
- **herdr** (https://github.com/herdrdev/herdr, site https://herdr.dev). "The runtime your coding agents live on."
  A Rust terminal multiplexer, like tmux built for agents. It keeps agent terminals alive in a background
  server through client exits and SSH drops, marks each pane working/blocked/idle, and agents can drive it
  through a CLI/socket API (spawn panes, prompt each other). It runs Claude Code, Codex, Cursor/Grok, OpenCode, etc.
- Licence Apache-2.0 (Cargo.toml + LICENSE). Some forks (e.g. fullerzz/herdr) carry AGPL-3.0 + commercial
  dual licensing, so the licence changed at some point. Pin a version after the change.
- Platform: Linux and macOS, Windows beta. One static Rust binary, works over SSH, so it suits a headless workspace well.
- Install: `curl -fsSL https://herdr.dev/install.sh | sh`, or `mise use -g herdr`, `brew install herdr`,
  or GitHub release binaries.
- Maturity: v0.9.5 (latest release, 2026-10-14). GitHub page showed about 54k stars. YC Fall 2026 company, solo founder (Ankara).
  The old URL github.com/ogulcancelik/herdr serves the same project. The founder's name matches, so it is
  probably the original account, but I did not confirm that.
- Same org: **herdr-core** (`hc`, headless agent-terminal server, static Linux build,
  `curl -fsSL https://releases.herdr.dev/core/install.sh | sh`) and **herdr-app** (desktop GUI). Both new and small.
- Other "herdr" results: ayamir/herdr and fullerzz/herdr are 0-star forks. herd-os/herd (Go) is unrelated.
- **Verdict: herdr = herdrdev/herdr. High confidence. Add it to the catalogue.**

### orca: several projects use the name; one fits clearly
- **Orca by Stably** (https://github.com/stablyai/orca, https://orca.dev). "The AI Orchestrator": a desktop
  app (Electron; macOS/Windows/Linux, plus iOS/Android companions) that runs many coding agents (Claude Code,
  Codex, OpenCode, Copilot, Amp, ...) in parallel git worktrees, with diffs, a browser and an `orca` CLI.
  MIT (Lovecast Inc.). About 124k stars on the GitHub page. v1.4.2xx, frequent releases (1.4.239 on 2026-10-24).
  - Server use: it has a headless runtime, `orca serve --pairing-address <tailscale-ip>`
    (`orca serve service install` makes a systemd user unit). You pair from the desktop/mobile app, and
    Orca's docs recommend Tailscale. This maps directly onto an Agora workspace joined over Tailscale/Headscale.
  - Linux install: `.deb`/`.rpm`/AppImage from GitHub releases (`orca-ide_<v>_amd64.deb`). On a minimal
    server it needs GUI libraries (for example `libasound2t64`). There is no apt repo and no standalone CLI package.
  - Telemetry: anonymous usage data. Opt-out is documented at orca.dev/docs/telemetry, but I could not read that page today.
- **orca-cli/orca**: MIT, 4 stars, 5 commits. It does the same job (parallel agents in worktrees plus an MCP server). Too immature.
- Unrelated: ORCA quantum chemistry (closed, academic licence), the Plotly `orca` image exporter
  (it owns the bare Homebrew name `orca`, so use `stablyai/orca/orca`), the GNOME Orca screen reader, and many small repos.
- **Verdict: orca = stablyai/orca. High confidence it is what the product owner meant. It is desktop-first.
  On a workspace, install only its headless `orca serve` part; the user keeps the desktop app on their laptop.**

## 2. Recommended default agent bundle (opt-in, 7 tools)
Keep the bundle small, prefer open source, and avoid anything that needs an account to install. The
proprietary CLIs go in a separate "vendor agents" bundle, which the group enables with its own account.

1. **herdr**: the product owner asked for it. One small binary, made for headless/SSH use, and
   agent sessions survive disconnects. Fits "agents live in the workspace" better than tmux.
2. **OpenCode** (MIT): the strongest open, provider-neutral CLI (Ollama/OpenAI-compatible endpoints,
   permission rules). Works with Agora's own model gateway, and no vendor account is needed.
3. **Claude Code** (from the signed apt repo): the most-used agent CLI. Signed repo, per-release signed
   manifest, and documented telemetry kill switch (`CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`). The group brings its own plan.
4. **Codex CLI** (Apache-2.0): open source, with a built-in bubblewrap sandbox. Covers OpenAI users.
5. **Anthropic sandbox-runtime (`srt`)** + apt `bubblewrap socat`: a cheap OS-level filesystem/network
   jail for agent CLIs and MCP servers. Works on ordinary VPSes (no KVM needed) and sits alongside wall-e.
6. **MCP research pack**: `mcp-server-fetch`, `mcp-server-git`, `@modelcontextprotocol/server-filesystem`,
   `arxiv-mcp-server`, `zotero-mcp-server` (counted as one bundle item). Covers literature, repos and files for researchers.
7. **MCP Inspector**: so groups can debug and audit any MCP server before connecting an agent to it.

Optional add-ons: **Orca server** (for groups that use the Orca desktop app), **Agent of Empires** or
**Claude Squad** (worktree multi-agent TUIs; Claude Squad is AGPL), **mini-SWE-agent** (AI/benchmark
groups), **Playwright MCP** (browser; heavy and risky), **gVisor** (container isolation without KVM),
**aider**, **Crush** (FSL source-available), **goose**, **Qwen Code**, **Mistral Vibe**, **Kimi Code**, **Pi**, **Hermes Agent**.
Vendor bundle (account required): Claude Code, Copilot CLI, Amp, Grok Build, Antigravity CLI, Kiro, Factory droid, Auggie.

## 3. Changes in 2026 that affect the catalogue
- **Cursor is now Grok Build**: SpaceX/xAI bought Anysphere, and cursor.com CLI docs now redirect to docs.grok.com.
  The CLI is `grok` (`curl -fsSL https://x.ai/cli/unified/install.sh | bash`). OpenAI model access there is uncertain.
- **Gemini CLI**: since 2026-06-18 free/consumer sign-in no longer works; it needs a paid API key or an enterprise
  licence. Individual users go to the **Antigravity CLI** (`agy`, proprietary).
- **Discontinued or frozen**: Continue (read-only), OpenHands CLI (replaced by Agent Canvas), Kimi CLI (Python, replaced by
  Kimi Code), Vibe Kanban (sunsetting), Crystal (deprecated, now Nimbalyst), Terragon (shut down 2026-01, snapshot only),
  Dagger container-use (archived), Daytona OSS repo (frozen June 2026, development now private), Plandex Cloud (wound down),
  official Postgres MCP server (archived; use crystaldba postgres-mcp). SWE-agent's maintainers point to mini-SWE-agent.
- **Renamed or moved**: goose is now `aaif-goose/goose` (Linux Foundation AAIF), Pi is now `@earendil-works/pi-coding-agent`,
  Claude Flow is now Ruflo, microsandbox is now `superradcompany`, Agent of Empires is now its own org, Open Interpreter is now a Codex fork (Apache-2.0).
- **Name traps**: PyPI `zotero-mcp` is a different project from `zotero-mcp-server`. npm `arxiv-mcp-server` is unrelated to the PyPI
  package. PyPI `kimi-code` is the archived legacy package. PyPI `open-interpreter` 0.4.3 is the old AGPL code. Homebrew `orca` is Plotly's.

## 4. Risks
- **Every agent CLI runs shell commands** as the workspace user. Some are permissive by default: Cline CLI
  `--auto-approve` defaults to true and it has no command deny list; Pi has no permission system at all; most
  harnesses have yolo/auto-accept modes. So wall-e has to cover the agent's real tool calls, not
  only MCP traffic, and an OS sandbox (srt/bwrap or gVisor) should back it up.
- **Ubuntu 24.04 AppArmor** restricts unprivileged user namespaces. Codex, Claude Code's sandbox and srt rely on
  bubblewrap and may need the `bwrap-userns-restrict` profile, or a sysctl/AppArmor change by agent-install. Test this on the Vultr image.
- **KVM**: microsandbox, E2B Embed and Firecracker need `/dev/kvm`. Most VPS plans do not provide nested
  virtualisation, so offer gVisor/bwrap there and microVM sandboxes only on bare metal or BYO servers.
- **curl | sh installers** (herdr, OpenCode, Amp, goose, Pi, Hermes, Kimi, Grok, Antigravity) fetch unpinned
  "latest" builds. agent-install should download a pinned release, check a SHA256 recorded in the catalogue
  (only Claude Code's signed manifest, Pi's SHA256SUMS and Amp's same-server checksum are published), and
  turn off self-updaters (`DISABLE_AUTOUPDATER=1` for Claude Code). Prefer signed apt repos (Claude Code, Crush, gVisor).
- **Telemetry is on by default** in Claude Code, Gemini/Qwen (`privacy.usageStatisticsEnabled`), Crush, Mistral Vibe, Kilo,
  Orca and Vibe Kanban. agent-install should write the opt-out env/config by default (Agora privacy defaults) and log that it did.
- **Hosted vendors see code**: Amp, Copilot, Grok Build, Auggie, Factory and Kiro send repo context to their servers.
  Groups must opt in knowingly. Agora should not preinstall vendor binaries; only fetch them on the group's request.
- **Network-exposed control planes** have weak or no auth: Orca serve pairing links, Agent Canvas, Agent Zero,
  Vibe Kanban, postgres-mcp SSE/HTTP, MCP Inspector, mcp-proxy, ContextForge (its README example binds 0.0.0.0). Bind to
  127.0.0.1 or the tailnet only, and never to the public interface.
- **Untrusted content**: fetch, Playwright, arXiv, Zotero and Semantic Scholar feed web/paper text into agents
  (prompt injection, and SSRF to tailnet hosts). This fits the CLAUDE.md rule on untrusted text, and wall-e
  egress rules should block private/tailnet ranges by default.
- **Licences**: Claude Squad and Devon are AGPL-3.0 (fine to use, but modifications served over a network must be shared). Crush is FSL
  (source-available, no competing product). The MCP reference servers are part MIT, part Apache-2.0 while they relicense.
- **Unverified today** (marked `verified: false`): Factory droid install, Kiro CLI on Linux, Docker Sandboxes on
  Ubuntu, Antigravity install URL (it came from a third-party guide), Codex/Copilot telemetry keys, Orca telemetry opt-out,
  Letta Code, Auggie, Semantic Scholar MCP (unvetted community package).
