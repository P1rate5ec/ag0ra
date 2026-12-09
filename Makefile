.PHONY: ci ci-postgres lock lock-check dev test lint compose-config secrets docker-build web-check live-local live-local-up live-local-down live-money live-money-up live-money-down
SERVICES := services
PY := $(SERVICES)/.venv/bin

dev:  ## run the API with dev auth and in-memory fakes on :8000
	cd $(SERVICES) && AGORA_DEV_AUTH=true .venv/bin/uvicorn agora.main:app --reload --port 8000

ci:  ## every CI job locally (docs/TESTING.md); GitHub Actions run the same script
	scripts/ci_local.sh

ci-postgres:  ## backend suite, concurrency pack and migrations on a throwaway Postgres 16 + pgvector
	scripts/ci_local.sh services-postgres concurrency migrations

lock:  ## regenerate services/requirements*.lock (hashed) after editing services/pyproject.toml
	scripts/ci_local.sh lock

lock-check:  ## fail if the locks do not match services/pyproject.toml
	scripts/ci_local.sh lock-check

test:  ## all service tests
	cd $(SERVICES) && .venv/bin/pytest

lint:  ## ruff over services
	cd $(SERVICES) && .venv/bin/ruff check agora tests

compose-config:  ## statically validate the stack (no containers started); uses .env.example values
	cd infra && docker compose --env-file .env.example --profile all config -q
	@for p in core id chat social video media proxy; do \
	  (cd infra && docker compose --env-file .env.example --profile $$p config -q) || exit 1; done
	python3 -c "import json;json.load(open('infra/keycloak/agora-realm.json'))"
	@echo compose-config ok

secrets:  ## create infra/.env with random secrets
	infra/scripts/gen-secrets.sh

docker-build:  ## build the API image (hashed lock, base image by digest)
	docker build -t agora-api:dev $(SERVICES)

web-check:  ## web app: install, lint, test, build
	cd web && npm ci && npm run lint && npm test --if-present && npm run build

live-local:  ## real services in throwaway local containers: up, migrations + suite on Postgres/pgvector + worker, down
	scripts/live_local.sh all

live-local-up:  ## start the throwaway local stack and leave it running
	scripts/live_local.sh up

live-local-down:  ## delete the throwaway local stack and its data
	scripts/live_local.sh down

live-money:  ## money rails on regtest/stripe-mock in throwaway containers (no real money): up, live tests, down
	scripts/live_money.sh all

live-money-up:  ## start the throwaway money-rail stack and leave it running
	scripts/live_money.sh up

live-money-down:  ## delete the throwaway money-rail stack
	scripts/live_money.sh down
