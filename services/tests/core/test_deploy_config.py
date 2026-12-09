"""Deployment configuration stays in step with the code (test-server lessons, integration 2026-12-07).

- Every AGORA_* variable read in services/agora (a Settings field or a literal "AGORA_..." name) is either wired or
  listed in an env example (infra/.env.example, infra/env/*.example, including the optional catalogue
  infra/env/optional.env.example) or passed by infra/docker-compose.yml. A variable that is read but listed nowhere
  is how AGORA_KEYCLOAK_WEBHOOK_SECRET silently never reached the api.
- The variables the test server needed reach the api (and the worker) through docker-compose.yml.
- The chat provisioner (AGORA_ZULIP_ADMIN_*) is created or promoted as an organization OWNER by every bootstrap.
"""
from __future__ import annotations

import re
from pathlib import Path

from agora.core.config import Settings

REPO = Path(__file__).resolve().parents[3]
AGORA = REPO / "services" / "agora"
INFRA = REPO / "infra"
# Literal strings that look like variables but are not read from the process environment.
NOT_ENV = {
    "AGORA_FEATURE",  # prefix test in core/release.py (AGORA_FEATURE_<MODULE>, AGORA_FEATURES_ENABLED)
    "AGORA_OUT",  # set INSIDE the neutral-ground sandbox container for the job (neutralground/container.py)
}


def _read_vars() -> set[str]:
    names = {"AGORA_" + n.upper() for n in Settings.model_fields}
    for p in AGORA.rglob("*.py"):
        names |= set(re.findall(r"""["'](AGORA_[A-Z0-9_]+)["']""", p.read_text()))
    return {n for n in names if not n.endswith("_") and n not in NOT_ENV}  # trailing "_" = a dynamic prefix


def _listed_text() -> str:
    files = [INFRA / ".env.example", INFRA / "docker-compose.yml", *sorted((INFRA / "env").glob("*.example"))]
    return "\n".join(p.read_text() for p in files)


def test_every_agora_variable_is_wired_or_listed():
    text = _listed_text()
    missing = sorted(v for v in _read_vars() if not re.search(rf"\b{v}\b", text))
    assert not missing, ("read in services/agora but in no env example nor docker-compose.yml; add them to "
                         f"infra/env/optional.env.example (or wire them): {missing}")


def _service_env(compose: str, anchor: str) -> str:
    start = compose.index(f"&{anchor}")
    return compose[start:compose.index("\n\n", start)]


def test_test_server_variables_reach_api_and_worker():
    compose = (INFRA / "docker-compose.yml").read_text()
    bridges = _service_env(compose, "agora-bridges")  # merged into both api and worker
    for v in ("AGORA_KEYCLOAK_WEBHOOK_SECRET", "AGORA_KEYCLOAK_WEBHOOK_ALLOWED_IPS", "AGORA_ZULIP_REALM_APPLY",
              "AGORA_CHAT_SAFETY_ENFORCE", "AGORA_CHAT_PUBLIC_URL"):
        assert re.search(rf"^\s+{v}: ", bridges, re.MULTILINE), v
    base = _service_env(compose, "agora-base")
    for v in ("AGORA_FEATURES_ENABLED", "AGORA_PAYMENTS_ACTIVATED", "AGORA_RELEASE_SHA", "AGORA_RELEASE_MANIFEST",
              "AGORA_RELEASE_COHORT_LABS", "AGORA_KILL_SWITCHES"):
        assert re.search(rf"^\s+{v}: ", base, re.MULTILINE), v
    worker = compose[compose.index("\n  worker:"):compose.index("\n  # ---- Split-out workers")]
    assert "AGORA_WORKER_THREADS:" in worker
    # the webhook key defaults to the one the Keycloak listener signs with, so the two cannot drift apart
    assert "${AGORA_KEYCLOAK_WEBHOOK_SECRET:-${KC_EVENT_WEBHOOK_SECRET" in bridges
    # compose `environment:` wins over env_file: the transitional file must no longer set the webhook variables
    transitional = (INFRA / "env" / "api-transitional.env.example").read_text()
    assert not re.search(r"^AGORA_KEYCLOAK_WEBHOOK_", transitional, re.MULTILINE)


def test_chat_provisioner_is_made_an_organization_owner():
    for script in (INFRA / "deploy" / "test-server" / "zulip-bootstrap.py", INFRA / "live-local" / "zulip" / "bootstrap.py"):
        if not script.exists() and "test-server" in script.parts:
            continue  # the public code copy ships without the private test-server folder
        src = script.read_text()
        tail = src[src.index("Agora Provisioner"):]
        assert "role=UserProfile.ROLE_REALM_OWNER" in tail, script  # created as owner
        assert "if admin.role != UserProfile.ROLE_REALM_OWNER:" in tail, script  # an existing admin is promoted
        assert "do_change_user_role(admin, UserProfile.ROLE_REALM_OWNER" in tail, script
