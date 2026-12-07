# Agora workspace bundles: AI area, research notes (2026-12-06)

The catalogue is in `ai.yaml` (76 entries, 38 marked `verified: true`). Versions came from the PyPI, npm
and Docker Hub APIs on 2026-12-06. The GitHub API and most vendor sites were blocked from the research
sandbox, so these are marked unverified: release-binary versions (llama.cpp, whisper.cpp, KoboldCpp,
llamafile), ghcr-only images (TEI, TGI) and some telemetry environment variables.

## 1. Recommended default bundles

**`ai-basic`** works on a CPU-only Vultr VPS (8 vCPU / 16 GB RAM or more). Everything in it is permissively licensed.
- Python venv `$AGORA_AI_VENV` (uv): `langchain langgraph pydantic-ai-slim[openai,anthropic] instructor lancedb`
  `sentence-transformers` (CPU torch index), `faster-whisper`. Pin versions with hashes.
- Ollama, native install, bound to 127.0.0.1:11434, with `OLLAMA_NO_CLOUD=1`. Start with one small Apache-2.0 model
  (a Qwen3 or Gemma 4 small variant).
- pgvector (it is already in Agora's stack), or Qdrant if a group wants a dedicated vector server.
- Optional: Open WebUI, unmodified with its branding kept, published only on 127.0.0.1 or the tailnet. Create the
  admin account during install, then set `ENABLE_SIGNUP=false`.

**`ai-gpu`** builds on `ai-basic` when a GPU is detected:
- Driver from `ubuntu-drivers install --gpgpu`, using the server-open branch.
- `nvidia-container-toolkit`.
- vLLM (`vllm/vllm-openai:v0.34.0`) for serving, or llama.cpp `server-cuda` for GGUF models.
- `nvtop` for monitoring.

**`ai-ops`** (opt-in): MLflow (Apache-2.0, lightweight) or Langfuse (MIT core; needs ClickHouse, Redis and MinIO, about 4 GB RAM),
plus OpenLLMetry instrumentation.
**`ai-eval`** (opt-in): Inspect AI (runs its agent sandbox in Docker) and promptfoo.

**Do not offer by default:**
- Source-available or restricted licences: n8n (SUL), Dify (multi-tenant and logo clauses), LobeHub (no derivative
  works), Arize Phoenix (ELv2), Weaviate/Meilisearch enterprise parts.
- AGPL: KoboldCpp, TabbyAPI.
- Paid: NVIDIA NIM.
- Maintenance mode: TGI and AutoGen. Their successors are vLLM/SGLang and Microsoft Agent Framework.
- Proprietary: LM Studio's engine.
- Desktop-only: Jan, GPT4All, MLX.

## 2. GPU detection (run as root, idempotent, read-only)

```bash
# Vendor by PCI ID: 10de NVIDIA, 1002 AMD, 8086 Intel. Class 0300 VGA, 0302 3D, 0380 display.
# The /sys fallback works when pciutils is missing.
detect_gpu() {
  local v c
  for d in /sys/bus/pci/devices/*; do
    c=$(cat "$d/class"); v=$(cat "$d/vendor")
    case "$c" in 0x0300*|0x0302*|0x0380*) ;; *) continue;; esac
    case "$v" in 0x10de) echo nvidia;; 0x1002) echo amd;; 0x8086) echo intel;; esac
  done | sort -u
}
lspci -nn | grep -Ei 'vga|3d|display'          # human-readable list (pciutils)
command -v nvidia-smi >/dev/null && nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader
lsmod | grep -E '^(nvidia|nouveau|amdgpu|xe|i915)\b'   # which kernel driver is loaded
ls /dev/nvidia* /dev/kfd /dev/dri/renderD* 2>/dev/null
mokutil --sb-state 2>/dev/null                  # Secure Boot on => use Canonical-signed modules, not DKMS
```
Intel iGPUs on a group's own server also report `0x8086`, so only treat Intel as a compute GPU when `clinfo` shows a
device. Vultr GPU images may come with drivers already installed: if `nvidia-smi -L` succeeds, skip the driver step.

## 3. Driver and runtime steps (Ubuntu 24.04, exact commands)

**NVIDIA, default route (Canonical-signed and Secure Boot-safe):**
```bash
apt-get update && apt-get install -y ubuntu-drivers-common pciutils
ubuntu-drivers list --gpgpu                      # shows nvidia-driver-XXX-server and -server-open
ubuntu-drivers install --gpgpu                   # or pin it: ubuntu-drivers install --gpgpu nvidia:XXX-server-open
apt-get install -y nvidia-utils-XXX-server       # gives you nvidia-smi; XXX is the branch chosen above
# NVSwitch (HGX 8x) only: apt-get install -y nvidia-fabricmanager-XXX libnvidia-nscq-XXX
reboot; nvidia-smi -L
```
**NVIDIA, alternative route (NVIDIA's repo, newest branch, open modules):**
```bash
wget https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2404/x86_64/cuda-keyring_1.1-1_all.deb
dpkg -i cuda-keyring_1.1-1_all.deb && apt-get update
apt-get install -y nvidia-open                   # headless: apt-get install -y libnvidia-compute nvidia-dkms-open
# CUDA toolkit is only needed for building: apt-get install -y cuda-toolkit
```
The repo key is `3bf863cc.pub`, fingerprint `EB693B3035CD5710E231E123A4B469963BF863CC`. Its self-signature is SHA-1, and
Debian 13 has rejected it since 2026-02-01 (Ubuntu may follow). From branch 590 onward the package names carry no branch
number; pin a branch with `nvidia-driver-pinning-<branch>`. DKMS modules are unsigned, so this route needs MOK enrolment
when Secure Boot is on.

**NVIDIA Container Toolkit (1.20.2-1):**
```bash
curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey | gpg --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
gpg --show-keys /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg   # expect ...DDCAE044F796ECB0
curl -s -L https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
 | sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' \
 > /etc/apt/sources.list.d/nvidia-container-toolkit.list
apt-get update && V=1.20.2-1 && apt-get install -y nvidia-container-toolkit=$V nvidia-container-toolkit-base=$V libnvidia-container-tools=$V libnvidia-container1=$V
nvidia-ctk runtime configure --runtime=docker && systemctl restart docker
docker run --rm --gpus all ubuntu nvidia-smi
```
NVIDIA's docs give only the short key ID `f796ecb0`. The full fingerprint
`C95B321B61E88C1809C4F759DDCAE044F796ECB0` is from memory, so confirm it on first fetch and pin it.

**AMD ROCm.** The current release is "ROCm Core SDK 10.2.0" per rocm.docs.amd.com; the previous line was 7.2.4. Uninstall 7.2.4 or older first.
```bash
mkdir -p --mode=0755 /etc/apt/keyrings
wget -qO- https://stable.repo.amd.com/rocm/gpg/packages.gpg | gpg --dearmor > /etc/apt/keyrings/amdrocm.gpg
# AMD publishes this as a deb822 file: /etc/apt/sources.list.d/amdrocm-stable.sources with
#   Types: deb / URIs: https://stable.repo.amd.com/rocm/core/packages/ubuntu2404/ / Suites: stable / Components: main
#   Architectures: amd64 / Signed-By: /etc/apt/keyrings/amdrocm.gpg
apt-get update
wget https://repo.radeon.com/amdgpu-install/31.70/ubuntu/noble/amdgpu-install_31.70.317000-1_all.deb
apt-get install -y ./amdgpu-install_31.70.317000-1_all.deb   # kernel driver (Radeon/Instinct); APUs use the inbox driver
apt-get install -y amdrocm10.2                                # or a single target, e.g. amdrocm10.2-gfx942
usermod -a -G render,video <workspace-user>; reboot
```
The older 7.2.4 route was: `amdgpu-install_7.2.4.70204-1_all.deb`, then `apt install amdgpu-dkms rocm`. AMD does not
publish a key fingerprint, so record it on first fetch.

**Intel (Arc / Battlemage / Lunar Lake; a group's own servers only):**
```bash
add-apt-repository -y ppa:kobuk-team/intel-graphics
apt-get install -y libze-intel-gpu1 libze1 intel-metrics-discovery intel-opencl-icd clinfo intel-gsc
gpasswd -a <user> render; clinfo | grep "Device Name"
```
Battlemage, Lunar Lake and Panther Lake need the 24.04 HWE kernel.

## 4. GPU price table (on-demand, USD per GPU-hour unless noted)

The pages were fetched 2026-12-05/06 through a fetch cache, and some cached copies had no date. Each row is
"price as listed on <date>". Monthly figures are hourly × 730.

| Provider | Card (VRAM) | Price as listed | ≈ Monthly | Listed on / source |
|---|---|---|---|---|
| Vultr | A16 1x (16 GB) | $0.471/h | ~$344 | 2026-12-06, vultr.com/pricing (cache date unknown) |
| Vultr | L40S 1x (48 GB) | $1.671/h | ~$1,220 | 2026-12-06, vultr.com/pricing + L40S product page; 36-mo prepaid $0.848 |
| Vultr | A40 1x (48 GB) | $1.712/h | ~$1,250 | 2026-12-06, vultr.com/pricing |
| Vultr | A100 80GB PCIe 1x | $2.397/h | ~$1,750 | 2026-12-06, vultr.com/pricing; 36-mo prepaid $1.29 |
| Vultr | GH200 1x (96 GB) | $1.99/h | ~$1,453 | 2026-12-06, vultr.com/pricing |
| Vultr | H100 (8x HGX only) | $1.99 to $2.99 per GPU (sources disagree) | 8x node ~$17.5k | pricing page $1.99; product page "from $2.30"; vpsbenchmarks $23.92/h per node |
| RunPod | L4 (24 GB) | $0.69/h | ~$504 | 2026-12-06, runpod.io/gpu-pricing (tier unstated) |
| RunPod | H100 PCIe / SXM | $2.89 / $4.39 | | 2026-12-06, runpod.io/gpu-pricing (Secure Cloud) |
| Lambda | A100 80GB / H100 (HGX) | $3.19 / $4.59 | | 2026-12-06, lambda.com/pricing (may be the 8x config rate) |
| Hyperstack | L40 / A100 PCIe / H100 PCIe | $1.00 / $1.40 / $2.70 | | 2026-12-05, hyperstack.cloud/gpu-pricing |
| DigitalOcean (Paperspace now part of it) | L40S / H100 | $1.57 / $4.41 | | 2026-12-06, digitalocean.com/pricing/gpu-droplets |
| Hetzner (dedicated, monthly) | GEX45 RTX PRO 4000 Blackwell (24 GB) | €214/mo + €209 setup | €214 | 2026-12-06, hetzner.com/gpu (ex VAT) |
| Hetzner | GEX63 RTX PRO 6000 Blackwell (96 GB) | €999/mo + €999 setup | €999 | 2026-12-06, hetzner.com/gpu (HEL1 only) |

Vultr has no L4. Its smallest GPU is the A16 (16 GB), which is enough for 8B models. A Vultr L40S left running costs about
$1,220 a month, so Agora's UI should default to hourly billing with auto-stop and a spend cap. All of this is unverified
for billing purposes: re-check through the Vultr API (`GET /v2/plans?type=vcg`) at order time.

**VRAM needed at 4-bit (Q4_K_M ≈ 4.8 bits/weight, plus KV cache for about 8k context):**

| Model size | Weights | Practical GPU |
|---|---|---|
| 7-8B | ~5 GB | 8 GB min; A16 16 GB / L4 24 GB comfortable; CPU-only works (16 GB RAM, a few tok/s) |
| 32B | ~19-20 GB | 24 GB card (short context); 48 GB (L40S/A40) comfortable |
| 70B | ~40-43 GB | 48 GB (L40S/A40) with modest context; 80 GB A100/H100 for long context or batching |
| gpt-oss-20b / 120b (MXFP4 MoE) | ~13 GB / ~63 GB | 16 GB / 80 GB |

## 5. Model licence table (warn the group when they pull a model)

| Model family | Licence | What to tell the group |
|---|---|---|
| Llama 3.x / 4 (Meta) | Llama Community License + AUP | Over 700M MAU needs a Meta licence; you must show "Built with Llama"; AUP applies. Llama 4 multimodal: rights NOT granted to EU-domiciled individuals or companies (end users are exempt). |
| Gemma 4 (Google, Apr 2026) | Apache-2.0 | Permissive. Gemma 1-3 remain under the Gemma Terms of Use + Prohibited Use Policy (restrictions flow down to derivatives). |
| Qwen3 family (Alibaba) | Apache-2.0 (most open weights) | Check each model card; a few older Qwen2.5 sizes use the Qwen/research licence. |
| Mistral 3 (Large 3, Ministral 3), Small/Magistral Small/Devstral | Apache-2.0 | Older Codestral and some models use MNPL/MRL (non-production / research only). |
| DeepSeek V3 / R1 | MIT | Permissive; check later releases' cards. |
| gpt-oss-20b/120b (OpenAI) | Apache-2.0 + usage policy | Permissive. |
| FLUX.1 [dev] (Black Forest Labs) | FLUX.1 [dev] Non-Commercial License | Model use must be non-commercial (paid licence for commercial use). FLUX.1 [schnell] is Apache-2.0. |
| Stable Diffusion 3.5 | Stability AI Community License | Free for research, non-commercial, and commercial use under $1M annual revenue; above that needs an Enterprise licence. |
| Whisper | MIT | Permissive. Piper voices: per-voice licence, some non-commercial. |

`agora-install` should show `ollama show --license <model>` or the HF card licence before the first pull, and log the
acceptance in the audit trail.

## 6. Risks and gotchas

1. **Exposed inference ports.** Ollama, llama-server, vLLM, LocalAI, Qdrant, Chroma, Phoenix, TEI and ComfyUI `--listen` have
   no auth by default. Ollama's Docker image binds 0.0.0.0 inside the container. Rule: publish only on `127.0.0.1` or the
   tailnet address, never `0.0.0.0` on a Vultr public IP, and set API keys where they exist. `agora-install` should verify this with
   `ss -ltnp` after install.
2. **Open WebUI licence** (since v0.6.6, Apr 2025): BSD-3 plus a branding clause. You may not alter, remove or replace "Open WebUI"
   branding unless there are at most 50 end users per rolling 30 days, written permission, or an enterprise licence. A CLA
   applies. Ship it unmodified and never white-label it as an Agora feature. First sign-up becomes admin.
3. **Dify licence**: no multi-tenant operation (one tenant = one workspace) without written permission, and the frontend
   logo/copyright cannot be changed. Agora provisioning Dify for many groups needs legal review (human item).
4. **n8n Sustainable Use License**: internal or non-commercial use only; no paid hosting of n8n for others. Docker
   `latest` is now 3.4.4, while npm `latest` is still the 2.50.7 v2 line.
5. **Supply chain.** LiteLLM PyPI 1.82.7 and 1.82.8 (2026-03-24) were backdoored (credential stealer, TeamPCP). Pin exact versions
   with hashes (`uv pip install --require-hashes`), pin Docker images by digest, and avoid `curl | sh` where a checksummed
   tarball exists (Ollama, LM Studio).
6. **Agent tool execution (`wall_e: true`).** smolagents' default local executor, AutoGen/AG2 local executors, Open WebUI
   Functions, Langflow/Flowise/n8n code nodes and Claude Agent SDK Bash all run model-chosen code with the workspace user's
   rights. Run them as the unprivileged workspace user, never in the docker group, and prefer Docker or a sandbox.
   Langflow CVE-2025-3248 (unauth RCE) was exploited in the wild.
7. **Docker group = root.** Every `method: docker` entry needs root to install, and users in the `docker` group are effectively root.
   Agora should run these containers as root-managed systemd/compose units, not give the workspace user the docker socket.
8. **Telemetry on by default** in CrewAI, Haystack, Qdrant, Weaviate, Meilisearch, AnythingLLM, Flowise, Langflow, n8n,
   Langfuse, promptfoo, vLLM and OpenAI Agents SDK (tracing to OpenAI). The YAML lists each opt-out variable; `agora-install`
   should write them into each unit's environment by default (privacy defaults).
9. **Source-available or paid traps:** LangGraph's `langgraph dev/up` pulls Elastic-2.0 `langgraph-api`; Phoenix is ELv2;
   Weaviate added a proprietary `wl/` directory in 2026; Meilisearch EE is BUSL-1.1; NVIDIA NIM production use is
   $4,500/GPU/year; W&B Server needs a licence; TensorRT-LLM includes NVIDIA-SLA kernels.
10. **Deprecations:** TGI is in maintenance mode (use vLLM/SGLang). AutoGen is superseded by Microsoft Agent Framework 1.0 (GA
    2026-04-03). Langfuse is now owned by ClickHouse (licence unchanged, MIT core).
11. **Money:** GPU plans bill even when idle. Vultr H100 and AMD Instinct are 8-GPU nodes only (about $15-17k/month). NGC/NIM,
    Anthropic and OpenAI keys are per-group human items, never Agora credentials.

## Sources (fetched 2026-12-05/06)
PyPI JSON API, registry.npmjs.org, hub.docker.com v2 API; raw.githubusercontent.com LICENSE files (open-webui, dify,
n8n, langfuse, lobe-chat, weaviate, meilisearch, flowise, koboldcpp, tabbyAPI, TensorRT-LLM, piper1-gpl, llama4 LICENSE/USE_POLICY);
TGI README; docs.ollama.com/faq; lmstudio.ai/docs/developer/core/headless_llmster; lmstudio.ai/blog/free-for-work;
docs.api.nvidia.com/nim/docs/product; docs.nvidia.com container-toolkit install guide and driver-installation-guide/ubuntu;
ubuntu.com/server/docs/how-to/graphics/install-nvidia-drivers; forums.developer.nvidia.com/t/359462 (SHA-1 key issue);
rocm.docs.amd.com (10.2.0 and 7.2.4 quick start); dgpu-docs.intel.com (PPA guide); vultr.com/pricing and product pages;
vpsbenchmarks.com/gpu_plans/vultr; runpod.io/gpu-pricing; lambda.com/pricing; hyperstack.cloud/gpu-pricing;
digitalocean.com/pricing/gpu-droplets; hetzner.com/gpu; devblogs.microsoft.com/agent-framework (1.0 GA);
docs.litellm.ai/blog/security-update-march-2026; openai.com/index/openai-to-acquire-promptfoo; opensource.googleblog.com (Gemma 4 Apache-2.0);
mistral.ai/news/mistral-3.
