"""Lane 5: safe defaults (group AI policy, profile visibility) and operational exposure (docs, health, body size)."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from agora.core import groups as core
from agora.core.config import get_settings
from agora.core.errors import Forbidden
from agora.modules.profile import service as profile_service
from tests.conftest import auth


def _prod_app(monkeypatch, key_dir: str | None = None):
    key_dir = key_dir or __import__("tempfile").mkdtemp(prefix="agora-keys-")
    from agora.main import create_app

    monkeypatch.setenv("AGORA_ENV", "production")
    monkeypatch.setenv("AGORA_DEV_AUTH", "0")
    monkeypatch.setenv("AGORA_INTERNAL_WEBHOOK_SECRET", "x" * 32)
    monkeypatch.setenv("AGORA_SECRETS_KEY", "k" * 44)
    monkeypatch.setenv("AGORA_DATABASE_URL", "postgresql://u:p@localhost/x")
    # Production also refuses the dev in-memory key service (core/config.py isolation_problems): a real key
    # service (local_file outside the DB) is part of a complete safe production config.
    monkeypatch.setenv("AGORA_KEY_SERVICE", "local_file")
    monkeypatch.setenv("AGORA_KEY_DIR", key_dir)
    # Process-wide production checks from the integration branch (public URLs, push, seals).
    monkeypatch.setenv("AGORA_PUBLIC_BASE_URL", "https://api.agora.example")
    monkeypatch.setenv("AGORA_OIDC_ISSUER", "https://id.agora.example/realms/agora")
    monkeypatch.setenv("AGORA_PUSH_DISABLED", "true")
    monkeypatch.setenv("AGORA_SEAL_ALLOW_SELF_ATTESTED", "true")
    monkeypatch.setenv("AGORA_JITSI_BASE_URL", "https://meet.agora.example")  # the public default is refused
    monkeypatch.setenv("AGORA_FEATURES_ENABLED", "launch")  # production refuses "all" (core.release, docs/RELEASE.md)
    monkeypatch.setenv("AGORA_ALLOW_FAKE_PROVIDERS", ",".join(__import__("agora.core.config", fromlist=["FAKE_KEYS"]).FAKE_KEYS))
    get_settings.cache_clear()
    try:
        return create_app()
    finally:
        get_settings.cache_clear()


# ---- group AI policy
def test_new_group_is_humans_only(client, make_user, db):
    a = make_user()
    r = client.post("/v1/groups", json={"name": "x"}, headers=auth(a))
    assert r.status_code == 201 and r.json()["ai_policy"] == "humans_only"
    g = core.create_group(db, "core", a.id)
    assert g.ai_policy == "humans_only"


def test_agent_cannot_join_or_read_default_group(db, make_user):
    a = make_user()
    agent = make_user("Bot", is_agent=True, owner_user_id=a.id)
    g = core.create_group(db, "g", a.id)
    with pytest.raises(Forbidden):
        core.add_member(db, g.id, agent.id)


def test_agent_tools_see_no_default_group(client, make_user, db, monkeypatch):
    # Needs the byoagent module on (core.release): at launch it is off and its routes answer 404 (tests/release).
    monkeypatch.setenv("AGORA_FEATURES_ENABLED", "all")
    from agora.core import groups as cg

    o = make_user()
    g = cg.create_group(db, "lab", o.id)
    db.commit()
    from tests.byoagent.test_byoagent import call, mk

    _, t = mk(client, o, ["groups.read", "groups.post"])
    assert g.id not in str(call(client, t["token"], "list_my_groups"))
    assert call(client, t["token"], "read_group_messages", {"group_id": g.id})["isError"]
    assert call(client, t["token"], "draft_group_post", {"group_id": g.id, "text": "hi"})["isError"]


def test_admin_opt_in_read_then_separate_post(client, make_user, db, connected=None):
    a, b = make_user(), make_user()
    gid = client.post("/v1/groups", json={"name": "x", "member_ids": []}, headers=auth(a)).json()["id"]
    core.add_member(db, gid, b.id)
    db.commit()
    url = f"/v1/groups/{gid}/ai-policy"
    assert client.put(url, json={"ai_policy": "read"}, headers=auth(b)).status_code == 403  # non-admin
    assert client.put(url, json={"ai_policy": "read"}, headers=auth(a)).json()["ai_policy"] == "read"
    assert client.put(url, json={"ai_policy": "post"}, headers=auth(a)).status_code == 422  # posting is separate
    r = client.put(url, json={"ai_policy": "post", "confirm_post": True}, headers=auth(a))
    assert r.status_code == 200 and r.json()["ai_policy"] == "post"
    assert client.put(url, json={"ai_policy": "post", "confirm_post": True}, headers=auth(b)).status_code == 403


def test_agent_cannot_change_policy(client, make_user, db):
    a = make_user()
    agent = make_user("Bot", is_agent=True, owner_user_id=a.id)
    gid = client.post("/v1/groups", json={"name": "x"}, headers=auth(a)).json()["id"]
    r = client.put(f"/v1/groups/{gid}/ai-policy", json={"ai_policy": "post", "confirm_post": True}, headers=auth(agent))
    assert r.status_code == 403


# ---- profile defaults
def test_profile_research_fields_not_public_by_default():
    d = profile_service.DEFAULT_VISIBILITY
    assert d["display_name"] == "public"
    for f in ("bio", "fields", "methods", "topics", "open_questions", "goals"):
        assert d[f] != "public", f


def test_stranger_sees_only_display_name(client, make_user):
    a, other = make_user("A"), make_user("D")
    client.patch("/v1/profile/me", headers=auth(a), json={"bio": "b", "fields": ["Physics"], "methods": ["m"], "topics": ["t"]})
    po = client.get(f"/v1/profile/{a.id}", headers=auth(other)).json()
    for f in ("bio", "fields", "methods", "topics", "open_questions"):
        assert f not in po
    mine = client.get("/v1/profile/me", headers=auth(a)).json()
    assert mine["fields"] == ["Physics"]  # owner-side data (used for matching) is intact


# ---- operational exposure
def test_dev_keeps_docs_and_minimal_health(client):
    assert client.get("/docs").status_code == 200
    assert client.get("/openapi.json").status_code == 200
    assert client.get("/healthz").json() == {"status": "ok"}


def test_prod_hides_docs_and_health_details(monkeypatch, tmp_path):
    app = _prod_app(monkeypatch, str(tmp_path / "keys"))
    with TestClient(app) as c:
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert c.get(path).status_code == 404
        assert c.get("/healthz").json() == {"status": "ok"}
        assert "failed" not in c.get("/readyz").text or c.get("/readyz").status_code == 503
        assert c.get("/v1/admin/health").status_code == 401


def test_admin_health_admin_only(client, make_user):
    u = make_user()
    assert client.get("/v1/admin/health", headers=auth(u)).status_code == 403
    r = client.get("/v1/admin/health", headers=auth(u, "admin"))
    assert r.status_code == 200 and "modules" in r.json()


def test_strict_modules_in_production(monkeypatch):
    from agora import main

    monkeypatch.setenv("AGORA_ENV", "production")
    get_settings.cache_clear()
    monkeypatch.setattr(main, "discover_modules", lambda: ["broken"])
    monkeypatch.setattr(main, "_try_import", lambda name: (_ for _ in ()).throw(ImportError("boom")))
    try:
        with pytest.raises(ImportError):
            main.load_modules()
    finally:
        get_settings.cache_clear()
    main.FAILED_MODULES.clear()


def test_oversize_body_413(client, make_user):
    u = make_user()
    big = "x" * (1_048_576 + 10)
    r = client.post("/v1/groups", content=big, headers={**auth(u), "Content-Type": "application/json"})
    assert r.status_code == 413
    # chunked (no Content-Length) is counted too
    r = client.post("/v1/groups", content=(c for c in [b"x" * 600_000, b"x" * 600_000]),
                    headers={**auth(u), "Content-Type": "application/json"})
    assert r.status_code == 413
    small = client.post("/v1/groups", json={"name": "ok"}, headers=auth(u))
    assert small.status_code == 201


def test_upload_route_has_larger_limit():
    from agora.core.http import BodySizeLimitMiddleware

    m = BodySizeLimitMiddleware(None, 1000, 5000)
    assert m._limit_for({"method": "POST", "path": "/v1/publishing/manuscripts/abc/figures"}) == 5000
    assert m._limit_for({"method": "POST", "path": "/v1/groups"}) == 1000
