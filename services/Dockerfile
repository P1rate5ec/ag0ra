# Agora API. Multi-stage, slim, non-root. Build context: services/
# Reproducible build: the base image is pinned by digest (tag python:3.12-slim, Python 3.12.16 when pinned) and the
# Python dependencies come from a hashed lock (requirements*.lock, made by `scripts/ci_local.sh lock` for Python 3.12).
# To move the base image: `docker buildx imagetools inspect python:3.12-slim`, replace the digest in PYTHON_IMAGE below.
ARG PYTHON_IMAGE=python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
FROM ${PYTHON_IMAGE} AS build
# Build with --build-arg EXTRAS=embeddings to include the self-hosted embedding model runtime (fastembed).
ARG EXTRAS=""
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /src
# EXTRAS picks the lock: "" -> requirements.lock, "embeddings" -> requirements-embeddings.lock,
# "embeddings,bitcoin" -> requirements-embeddings-bitcoin.lock. Every pinned package is checked against its hash, then
# Agora itself is installed without resolving anything (--no-deps). A missing lock fails the build. embit ships only
# as an sdist: its hash is checked, but the setuptools its isolated build uses is not pinned.
COPY pyproject.toml requirements*.lock ./
RUN lock="requirements${EXTRAS:+-$(echo "$EXTRAS" | tr ',' '-')}.lock" \
 && test -f "$lock" || { echo "no lock for EXTRAS=$EXTRAS ($lock); add it to scripts/ci_local.sh lock" >&2; exit 1; } \
 && python -m venv /opt/venv \
 && /opt/venv/bin/pip install --require-hashes --prefer-binary -r "$lock"
COPY agora ./agora
# The build backend (setuptools) also comes from a hashed lock, so nothing unpinned is fetched for the build either.
RUN /opt/venv/bin/pip install --require-hashes --prefer-binary -r requirements-build.lock \
 && /opt/venv/bin/pip install --no-deps --no-build-isolation ".${EXTRAS:+[$EXTRAS]}"

# infra/ (workspace templates and agora-install with its catalogue). The build context is services/, so infra/ comes
# in as a NAMED build context that replaces this stand-in stage:
#   docker build --build-context infra=../infra services/      (compose: build.additional_contexts: {infra: ../infra})
# Built without it, the stand-in's empty folders are copied: workspaces then cannot render cloud-init and tool
# bundles report "catalogue missing" instead of the build failing.
FROM ${PYTHON_IMAGE} AS infra
RUN mkdir -p /workspace-templates /workspace-installs

FROM ${PYTHON_IMAGE} AS runtime
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN groupadd --system --gid 10001 agora && useradd --system --uid 10001 --gid agora --home /app --shell /usr/sbin/nologin agora
COPY --from=build /opt/venv /opt/venv
WORKDIR /app
# Alembic config and revisions, for the `migrate` service (alembic upgrade head).
COPY alembic.ini ./
COPY migrations ./migrations
COPY --from=infra /workspace-templates /app/infra/workspace-templates
COPY --from=infra /workspace-installs /app/infra/workspace-installs
ENV AGORA_WORKSPACE_TEMPLATES_DIR=/app/infra/workspace-templates AGORA_WORKSPACE_INSTALLS_DIR=/app/infra/workspace-installs
RUN mkdir -p /app/.cache && chown agora:agora /app/.cache
USER agora
EXPOSE 8000
# --no-access-log: uvicorn's access line carries raw paths and client addresses; the app logs its own redacted line.
# X-Forwarded-For / -Proto are trusted only from FORWARDED_ALLOW_IPS (uvicorn reads this variable for
# --forwarded-allow-ips; comma separated IPs or CIDRs). The default trusts loopback only, so another container on the
# same network cannot spoof client addresses (per-IP limits, IP hashing). Set it to the reverse proxy's address:
# infra/docker-compose.yml gives Caddy a fixed IP on the edge network and sets it for the API.
ENV FORWARDED_ALLOW_IPS=127.0.0.1
CMD ["uvicorn", "agora.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--no-access-log"]
