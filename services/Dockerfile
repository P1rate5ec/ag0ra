# Agora API. Multi-stage, slim, non-root. Build context: services/
FROM python:3.12-slim AS build
# Build with --build-arg EXTRAS=embeddings to include the self-hosted embedding model runtime (fastembed).
ARG EXTRAS=""
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /src
COPY pyproject.toml ./
COPY agora ./agora
RUN python -m venv /opt/venv && /opt/venv/bin/pip install ".${EXTRAS:+[$EXTRAS]}"

# infra/ (workspace templates and agora-install with its catalogue). The build context is services/, so infra/ comes
# in as a NAMED build context that replaces this stand-in stage:
#   docker build --build-context infra=../infra services/      (compose: build.additional_contexts: {infra: ../infra})
# Built without it, the stand-in's empty folders are copied: workspaces then cannot render cloud-init and tool
# bundles report "catalogue missing" instead of the build failing.
FROM python:3.12-slim AS infra
RUN mkdir -p /workspace-templates /workspace-installs

FROM python:3.12-slim AS runtime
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
CMD ["uvicorn", "agora.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*", "--no-access-log"]
