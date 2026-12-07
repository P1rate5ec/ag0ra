#!/usr/bin/env bash
# Real-install smoke test, run inside a clean ubuntu:24.04 container (see README). Usage: bash /smoke.sh <bundles...>
# Expects /src = this folder (read-only) and, behind a TLS-intercepting proxy, its CA at /ca.crt.
set -e
cp /ca.crt /usr/local/share/ca-certificates/proxy.crt 2>/dev/null || true
apt-get update -q >/dev/null && DEBIAN_FRONTEND=noninteractive apt-get install -y -q jq curl ca-certificates >/dev/null
mkdir -p /usr/local/share/ca-certificates && cp /ca.crt /usr/local/share/ca-certificates/proxy.crt && update-ca-certificates >/dev/null
cd /src
./agora-install doctor
./agora-install apply "$@" --yes
echo "=== SECOND RUN (should install nothing)"
./agora-install apply "$@" --yes
echo "=== STATUS"; ./agora-install status
echo "=== VERIFY"; ./agora-install verify || true
echo "=== AUDIT"; ./agora-install audit 12
echo "=== TOOLS"; for c in uv pixi node opencode aider codex marimo datasette hugo syft grype srt mcp-server-fetch ollama; do printf '%s: ' $c; (command -v $c >/dev/null && echo ok) || echo MISSING; done
/opt/agora/envs/ai/bin/python -c "import langchain, langgraph, pydantic_ai, instructor, lancedb; print('ai env ok')"
/opt/agora/envs/data/bin/python -c "import polars; print('polars', polars.__version__)"
/opt/agora/envs/chemistry-conda/.pixi/envs/default/bin/obabel -V
ls /etc/profile.d/agora-*; head -3 /etc/profile.d/agora-privacy.sh
