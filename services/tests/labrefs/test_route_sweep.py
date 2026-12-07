"""Every labrefs / folklore / outsideear route with a path id, called by an unrelated user with an unknown id, must
answer the same 404 "not found" (or 422 for a missing body): never 2xx, never 5xx, never a different message."""
import re

from tests.conftest import auth

PREFIXES = ("/v1/labrefs", "/v1/folklore", "/v1/outsideear")


def test_stranger_sweep(client, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_FLAG_LABREFS", "1")
    monkeypatch.setenv("AGORA_FLAG_FOLKLORE", "1")
    stranger = make_user()
    spec = client.app.openapi()
    checked = 0
    for path, ops in spec["paths"].items():
        if not path.startswith(PREFIXES) or "{" not in path or "/admin/" in path:
            continue
        url = re.sub(r"\{\w+\}", "nonexistent0001", path)
        for method in ops:
            r = client.request(method.upper(), url, headers=auth(stranger), json={})
            assert r.status_code in (404, 422), (method, path, r.status_code, r.text)
            if r.status_code == 404:
                assert r.json() == {"detail": "not found"}, (method, path, r.text)
            unauth = client.request(method.upper(), url, json={})
            assert unauth.status_code in (401, 422), (method, path, unauth.status_code)
            checked += 1
    assert checked >= 15
