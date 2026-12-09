"""Review finding 8: the release gate counts the per-member rate limit once per request, and a failed session
commit inside the gate answers with the gate's 404, not a 500."""
from __future__ import annotations

from fastapi.testclient import TestClient

from agora.core import db as core_db
from agora.core.config import get_settings
from tests.conftest import auth


def _client(launch, **env: str) -> TestClient:
    from agora.main import create_app

    for k, v in env.items():
        launch.setenv(k, v)
    get_settings.cache_clear()
    return TestClient(create_app())


def test_gated_route_counts_the_member_limit_once(launch, make_user):
    tester = make_user("T", age_checked=True)
    launch.setenv("AGORA_FEATURE_MISSINGPIECE", "labs")
    launch.setenv("AGORA_RELEASE_COHORT_LABS", tester.id)
    try:
        with _client(launch, AGORA_USER_RATE_LIMIT_PER_MINUTE="4") as c:
            codes = [c.get("/v1/missingpiece/board", headers=auth(tester)).status_code for _ in range(5)]
    finally:
        get_settings.cache_clear()
    # once per request (gate + route share the request state); over the limit: 429 like any route (before: 404)
    assert codes == [200, 200, 200, 200, 429]


def test_failed_commit_in_the_gate_is_a_404_not_a_500(launch, make_user):
    tester = make_user("T", age_checked=True)
    launch.setenv("AGORA_FEATURE_MISSINGPIECE", "labs")
    launch.setenv("AGORA_RELEASE_COHORT_LABS", tester.id)

    def failing_db():
        s = core_db.session_factory()()
        try:
            yield s
            raise RuntimeError("commit failed")  # e.g. the database went away between read and commit
        finally:
            s.close()

    try:
        with _client(launch) as c:
            c.app.dependency_overrides[core_db.get_db] = failing_db
            r = c.get("/v1/missingpiece/board", headers=auth(tester))
    finally:
        get_settings.cache_clear()
    assert r.status_code == 404 and r.json() == {"detail": "Not Found"}
