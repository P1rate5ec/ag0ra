"""infra/docker-compose.yml healthchecks must probe routes that exist in production (/docs is removed there)."""
from __future__ import annotations

import re
from pathlib import Path

import yaml
from fastapi.testclient import TestClient

from tests.security.test_l5_defaults import _prod_app

COMPOSE = Path(__file__).resolve().parents[3] / "infra" / "docker-compose.yml"


def _probe_paths() -> dict[str, str]:
    services = yaml.safe_load(COMPOSE.read_text())["services"]
    out = {}
    for name, svc in services.items():
        test = " ".join(map(str, (svc.get("healthcheck") or {}).get("test") or []))
        m = re.search(r"https?://(?:127\.0\.0\.1|localhost):8000(/[^'\" )]*)", test)
        if m:
            out[name] = m.group(1)
    return out


def test_api_healthcheck_probes_a_route_served_in_production(monkeypatch):
    paths = _probe_paths()
    assert paths.get("api") == "/healthz"
    app = _prod_app(monkeypatch)
    with TestClient(app) as c:
        for name, path in paths.items():
            assert c.get(path).status_code == 200, f"{name} healthcheck probes {path}, which production does not serve"
