# BYO and paid tools: notes (researched 2026-12-06)

Companion to `byo.yaml` (63 entries, 19 checked against official pages today). Research was limited by a shared web-fetch
budget, so most prices are "not captured". Entries marked `verified: false` need a second look before they ship.

## Swap table: if you pay for X, the open option is Y
- MATLAB / Simulink -> `octave`, `julia`, `python-scientific` (numpy/scipy), `openmodelica` (for Simulink-style models), `scilab`
- Mathematica / Maple / Wolfram Engine -> `sagemath`, `sympy`, `maxima`, `cas-classic`, `julia`
- Stata / SPSS / JMP / SAS -> `r-cran-r2u` + `r-tidyverse`, `pspp` (reads .sav), `jasp`, `jamovi`
- GraphPad Prism / Origin -> `jasp`, `jamovi`, `labplot`, `veusz`, R/ggplot2
- Gurobi / CPLEX / MOSEK / Xpress -> `open-optimization` (HiGHS, SCIP 10 Apache-2.0, OR-Tools), `clarabel`/`scs` for conic
- COMSOL / Ansys / Abaqus -> `fenicsx`, `fem-solvers`, `code-aster`, `openfoam`, `calculix`, `elmer`, `su2`
- Schrodinger -> `rdkit`, `openmm`, `gromacs`, `pymol-open-source`, `openbabel`, `chemprop`
- Gaussian -> `psi4`, `cp2k`, `xtb-crest`, `nwchem` (ORCA is free for academics but not open source)
- VASP -> `quantum-espresso`, `cp2k`, `abinit`, `gpaw`, `ase-pymatgen`
- Geneious / SnapGene -> `ugene`, `python-bio`, `bio-core-cli`, `bioconductor`
- Tableau / Power BI -> `superset`, `metabase`, `redash`, `grafana`, `observable-framework`
- JetBrains IDEs / Windsurf / Grok Build (ex-Cursor) -> `code-server`, `openvscode-server`, `positron-server`, `zed-remote` + `opencode`/`aider`
- Claude plan / ChatGPT plan / Copilot -> `opencode`, `aider`, `goose`, `crush` with local `ollama`/`vllm` models
- Anthropic / OpenAI / Gemini / Mistral / OpenRouter APIs -> `ollama`, `vllm`, `llama-cpp`, `sglang`, with `litellm-proxy` as the router
- Hugging Face PRO / NVIDIA NIM -> `vllm`, `tgi`, `sglang`, `ollama`
- Weights & Biases -> `mlflow`, `langfuse`, `arize-phoenix`
- Overleaf Pro / Server Pro -> `overleaf-ce` (trusted groups only), `typst`, `quarto`, `texlive-full`
- Zotero Storage / Mendeley / EndNote / Paperpile -> `zotero-desktop` with Nextcloud WebDAV, `jabref`
- Elicit / Consensus / scite -> `paper-qa`, `semantic-scholar-mcp`, `arxiv-mcp-server`, `zotero-mcp`
- Grammarly -> `languagetool` (self-hosted server), `vale`
- DeepL -> `libretranslate`, `argos-translate`, local LLM via `ollama`
- Adobe CC / Firefly API -> `gimp`, `krita`, `inkscape`, `scribus`, `darktable`, `kdenlive-audacity`; `comfyui`/`invokeai` for generative images
- Figma / Canva / Affinity -> `penpot`, `excalidraw`, `tldraw`, `inkscape`, `scribus`
- DaVinci Resolve -> `kdenlive-audacity`, `shotcut`, `blender` (VSE), `natron`
- Autodesk Maya / Fusion / AutoCAD -> `blender`, `freecad`, `openscad`, `librecad`, `kicad`
- Google Analytics -> `plausible-ce`, `matomo`, `umami`, `posthog-hobby`
- HubSpot / Mailchimp -> `twenty-crm`, `mautic`, `listmonk`
- Zapier -> `activepieces` (MIT core), `n8n` (fair-code, not OSI), `node-red`
- Notion -> `affine`, `appflowy`, `docmost`
- Semrush / Ahrefs -> no real open equivalent; own-site analytics (`matomo`, `plausible-ce`) plus the free Search Console API

Ids in this table that no sibling catalogue has yet: abinit, affine, appflowy, argos-translate, calculix, cbc, clarabel, docmost,
elmer, gpaw, jabref, labplot, languagetool, librecad, libretranslate, maxima, natron, nextcloud-webdav, node-red, nwchem,
openscad, or-tools, paper-qa, python-scientific, scilab, scs, shotcut, su2, sympy, ugene, vale, veusz (highs/scip/or-tools
already sit inside `open-optimization`).

## Where each paid tool can run
- Native headless and BYO works well: MATLAB (mpm + matlab-proxy in the browser), Wolfram Engine, Stata console, Gurobi/MOSEK/
  Xpress/CPLEX (pip), agent CLIs (Claude Code, Codex, Copilot CLI), VASP/Gaussian (group's own binaries), NIM (GPU).
- Webtop GUI: Simulink, Mathematica notebook, Maple, COMSOL/Ansys/Abaqus GUIs, Geneious (Ubuntu 24.04 supported), SnapGene,
  Schrodinger Maestro, Maya, DaVinci Resolve (needs a real GPU, 32 GB RAM; officially Rocky Linux only).
- Web-only, used in the member's own browser: MATLAB Online, SAS OnDemand, Overleaf, Figma, Canva, Adobe web apps, Zapier, research AI SaaS, Tableau Cloud.
- Not on Linux at all: SPSS desktop (IBM says not supported), JMP, Origin, Prism, Adobe CC desktop, Affinity (Linux "in active
  development" per Canva, Nov 2026, no date), Fusion/AutoCAD, Power BI Desktop. Tableau Server does run on Ubuntu 24.04 but needs 128 GB RAM.

## Install rules
- Agora scripts never accept a licence for the user: no `--accept-vendor-licenses` (mpm), no `-auto` with agreement flags, no
  pre-downloaded vendor media. Free or open clients (gurobipy, codex, matlab-proxy, SDKs) may be preinstalled. Licensed media
  (Stata, COMSOL, Ansys, Mathematica, Wolfram Engine) is downloaded by the member from their own account.
- Wolfram Engine's free licence forbids redistribution and producing papers/reports for organisational use. Most research
  groups need Mathematica or a site licence instead. The catalogue must say so.
- Claude Code: Anthropic's docs say a platform that preinstalls or runs Claude Code in hosted sandboxes needs the Commercial
  Terms, must not modify the binary or remove auth methods, must not resell or intermediate usage, and must not collect or store
  Claude.ai credentials. Each member signs in themselves. A human should confirm Agora's position (NEEDS_HUMAN).

## Storing BYO keys and licence files (recommendation)
1. **Default: per-user files, never shared.** Each member's keys live in their own Linux account: `~/.config/agora/secrets.env`
   (mode 0600, dir 0700), loaded into their own shell or `systemd --user` units via `EnvironmentFile=`. Licence files go in the
   vendor's per-user location (`~/.matlab/R2026b_licenses/`, `~/gurobi.lic`, `~/mosek/mosek.lic`, `~/.authinfo` for saspy).
   Vendor logins stay where the tool puts them (`~/.claude`, `~/.codex/auth.json`, keyring for Copilot) and are never copied.
2. **Encrypted at rest (better):** `pass` (apt, GPG) or `age` (apt) / `sops`+age (sops from upstream .deb) so files are
   encrypted with the member's own key; tools read them through helpers (Claude Code `apiKeyHelper`, `git-credential-*`,
   `op`-style `$(pass show anthropic)` wrappers). Home directories should also be encrypted at the disk level.
3. **Group vault for things that really are shared** (network-licence server addresses, a group-owned API key bought for an
   agent): the group's Vaultwarden, with access per collection; members pull with the Bitwarden CLI (`bw`). Vaultwarden does
   not implement Bitwarden Secrets Manager (`bws`); not verified today.
4. **systemd-creds** suits system services (e.g. an agent service that needs one key): `systemd-creds encrypt` +
   `LoadCredentialEncrypted=`, read from `$CREDENTIALS_DIRECTORY`, bound to the host/TPM. Per-user `systemd-creds --user` is newer
   than Ubuntu 24.04's systemd 255 (believed to arrive in v256; not verified), so don't rely on it for members.
5. Never: `/etc/environment`, group-readable dotfiles, keys in git, keys in agent system prompts, or one shared `GH_TOKEN`
   (it silently overrides every member's own Copilot login).

Env vars and paths the CLIs read: `ANTHROPIC_API_KEY` (Claude Code also `apiKeyHelper`); `OPENAI_API_KEY` (Codex:
`codex login --with-api-key`, `~/.codex/auth.json`); `GEMINI_API_KEY`, or `GOOGLE_API_KEY` + `GOOGLE_CLOUD_PROJECT` +
`GOOGLE_CLOUD_LOCATION` / `GOOGLE_APPLICATION_CREDENTIALS` for Vertex; `COPILOT_GITHUB_TOKEN` > `GH_TOKEN` > `GITHUB_TOKEN`;
`MISTRAL_API_KEY`; `OPENROUTER_API_KEY`; `HF_TOKEN`; `WANDB_API_KEY`; `NGC_API_KEY`; `XAI_API_KEY`; `DEEPL_AUTH_KEY`;
`MLM_LICENSE_FILE=port@host` (MATLAB; or `matlab -c`); `GRB_LICENSE_FILE` (Gurobi); `MOSEKLM_LICENSE_FILE`; `XPAUTH_PATH`;
`ANSYSLMD_LICENSE_FILE`; Wolfram: `wolframscript -activate` or a `mathpass` file / MathLM server. Vendor-specific ones not
re-checked today: MOSEK, Xpress, Ansys, COMSOL (`LMCOMSOL_LICENSE_FILE`), Schrodinger (`SCHROD_LICENSE_FILE`).

## Account-sharing rules (one person's subscription must not serve the group)
- **Claude (Pro/Max/Ultra):** Consumer Terms s.2 (eff. 2025-10-08): no sharing of login, API key or credentials, and no making
  the account available to anyone else. Limits assume individual use. Groups: Team plan seats, or a Console org with per-member keys.
- **ChatGPT (Plus/Pro):** Terms of Use: "You may not share your account credentials or make your account available to anyone
  else." Groups: Business seats, or API keys.
- **GitHub Copilot:** "A seat is a license for one user"; individual plans are tied to one account; GitHub ToS: a login may be
  used by one person only.
- **MATLAB:** Individual = one named user; Designated Computer = one machine; for groups use Concurrent / Network Named User
  served by a licence server, or each member's Campus-Wide account. Exact agreement wording not re-read today.
- **Gurobi / MOSEK / Wolfram / Stata single-user:** licences are personal; use floating/token-server or network editions for groups.
- **VASP / Gaussian / Schrodinger:** licensed to a group or site; access limited to registered members, never across Agora groups.
- Agora UI should label every BYO item "personal: sign in with your own account" and must not offer to "share my key with the group".

## Risks
- **Terms drift:** prices and plans changed a lot in 2026 (Copilot usage billing from 2026-06-01; ChatGPT Go and Pro tiers;
  Claude Ultra; Cursor renamed Grok Build; Gemini CLI free tier replaced by Antigravity CLI on 2026-06-18; HF free credits gone).
  Re-verify yearly; store `cost` with a date.
- **Credential theft on a shared box:** any group admin with root can read members' keys. Say so plainly in the UI; offer
  encrypted-at-rest options and short-lived/scoped keys with spend caps.
- **Prompt-injection exfiltration:** agents with web/MCP access can be tricked into printing env vars. Load keys only into the
  processes that need them and do not export them shell-wide by default.
- **Licence-server exposure:** FlexNet/MathLM/token servers must be reachable only over the tailnet, never the public internet.
- **GPU-only tools** (Resolve, NIM, Maya viewport) fail on CPU workspaces: gate them on GPU availability.
- **Data residency:** SaaS items (Elicit, Grammarly, DeepL Free, Figma/Canva MCP, GA4) send group data to vendors; warn before use.
