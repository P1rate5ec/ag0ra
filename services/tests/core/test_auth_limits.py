"""Audit H6 (rate limits, malformed JWTs, JWKS failure cache), M5 (dev tokens only on local setups) and M6
(create_all only for tests or an explicit opt-in)."""
from __future__ import annotations

import base64
import json

import jwt
import pytest
from fastapi.testclient import TestClient

from agora.core import auth as core_auth
from agora.core import db as core_db
from agora.core.config import get_settings
from agora.core.http import AnonRateLimiter, RedisRateLimiter, has_plausible_credential
from tests.conftest import auth


def _app(monkeypatch, **env: str) -> TestClient:
    from agora.main import create_app

    for k, v in env.items():
        monkeypatch.setenv(k, v)
    get_settings.cache_clear()
    return TestClient(create_app())


def _b64(obj: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()


GOOD_SHAPE = f"{_b64({'alg': 'RS256', 'kid': 'k1', 'typ': 'JWT'})}.{_b64({'sub': 'x'})}.c2ln"


# ---- H6: limits ----------------------------------------------------------------------------------------------
def test_junk_authorization_header_no_longer_skips_the_anon_limit(monkeypatch):
    with _app(monkeypatch, AGORA_ANON_RATE_LIMIT_PER_MINUTE="3") as c:
        codes = [c.get("/healthz", headers={"Authorization": "x"}).status_code for _ in range(5)]
    get_settings.cache_clear()
    assert codes == [200, 200, 200, 429, 429]


def test_ip_limit_applies_to_authenticated_requests(monkeypatch, make_user):
    u = make_user()
    with _app(monkeypatch, AGORA_IP_RATE_LIMIT_PER_MINUTE="4") as c:
        codes = [c.get("/v1/account/me", headers=auth(u)).status_code for _ in range(6)]
    get_settings.cache_clear()
    assert codes[:4] == [200] * 4 and codes[4:] == [429, 429]


def test_per_user_limit_after_auth(monkeypatch, make_user):
    a, b = make_user(), make_user()
    with _app(monkeypatch, AGORA_USER_RATE_LIMIT_PER_MINUTE="2") as c:
        codes_a = [c.get("/v1/account/me", headers=auth(a)).status_code for _ in range(3)]
        code_b = c.get("/v1/account/me", headers=auth(b)).status_code
    get_settings.cache_clear()
    assert codes_a == [200, 200, 429] and code_b == 200


def test_limiter_evicts_empty_keys():
    lim = AnonRateLimiter(5, max_keys=3)
    for i in range(3):
        assert lim.allow(f"k{i}", 0)
    assert len(lim) == 3
    assert lim.allow("k9", 100)  # past the window: the sweep drops the three stale keys
    assert len(lim) == 1
    assert lim.allow("k9", 300) and len(lim) == 1  # the key's own expired entries are dropped, not accumulated


class _FakeRedis:
    def __init__(self, fail: bool = False) -> None:
        self.counts: dict[str, int] = {}
        self.fail = fail

    def pipeline(self):
        outer = self

        class P:
            def __init__(self) -> None:
                self.key = ""

            def incr(self, k):
                self.key = k

            def expire(self, k, s):
                pass

            def execute(self):
                if outer.fail:
                    raise ConnectionError("down")
                outer.counts[self.key] = outer.counts.get(self.key, 0) + 1
                return [outer.counts[self.key], True]
        return P()


def test_redis_limiter_shared_and_falls_back():
    r = _FakeRedis()
    a = RedisRateLimiter(r, "ip", 2, AnonRateLimiter(2))
    b = RedisRateLimiter(r, "ip", 2, AnonRateLimiter(2))  # a second process sharing the counter
    assert a.allow("x", 0) and b.allow("x", 1) and not a.allow("x", 2)
    down = RedisRateLimiter(_FakeRedis(fail=True), "ip", 1, AnonRateLimiter(1))
    assert down.allow("y") and not down.allow("y")


# ---- H6: malformed JWTs never reach the key lookup ------------------------------------------------------------
@pytest.mark.parametrize("token", ["x", "a.b", "a.b.c.d", "a..c", "a.b.c!", "e30.e30.c2ln",
                                   f"{_b64({'alg': 'none', 'kid': 'k'})}.e30.c2ln",
                                   f"{_b64({'alg': 'HS256', 'kid': 'k'})}.e30.c2ln",
                                   f"{_b64({'alg': 'RS256'})}.e30.c2ln", "Zm9v.e30.c2ln" + "A" * 9000])
def test_malformed_jwt_rejected_before_jwks(token, monkeypatch, client):
    def no_lookup():
        raise AssertionError("JWKS client must not be used for a malformed token")

    monkeypatch.setattr(core_auth, "_jwks_client", no_lookup)
    with pytest.raises(core_auth.MalformedToken):
        core_auth.decode_token(token)
    assert client.get("/v1/account/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert not has_plausible_credential(f"Bearer {token}")


def test_jwks_failure_is_cached_briefly(monkeypatch):
    calls = {"n": 0}

    class Down:
        def get_signing_key_from_jwt(self, token):
            calls["n"] += 1
            raise jwt.PyJWKClientConnectionError("unreachable")

    monkeypatch.setattr(core_auth, "_jwks_client", lambda: Down())
    monkeypatch.setattr(core_auth, "_jwks_down_until", 0.0)
    for _ in range(3):
        with pytest.raises(jwt.PyJWKClientConnectionError):
            core_auth.decode_token(GOOD_SHAPE)
    assert calls["n"] == 1
    assert has_plausible_credential(f"Bearer {GOOD_SHAPE}")


# ---- M5: dev tokens -----------------------------------------------------------------------------------------
def test_dev_auth_refused_at_startup_with_public_url(monkeypatch):
    from agora.main import create_app

    monkeypatch.setenv("AGORA_PUBLIC_BASE_URL", "https://agora.example.org")
    get_settings.cache_clear()
    with pytest.raises(RuntimeError, match="AGORA_DEV_AUTH"):
        create_app()
    get_settings.cache_clear()


@pytest.mark.parametrize("env,url,host,ok", [
    ("dev", "http://localhost:8000", "203.0.113.9", True),
    ("test", "http://127.0.0.1:8000", "203.0.113.9", True),
    ("dev", "https://agora.example.org", "127.0.0.1", True),
    ("dev", "https://agora.example.org", "203.0.113.9", False),
    ("dev", "https://agora.example.org", "testclient", False),
    ("test", "https://agora.example.org", "testclient", True),
    ("staging", "http://localhost:8000", "127.0.0.1", False),
    ("production", "http://localhost:8000", "127.0.0.1", False),
])
def test_dev_auth_allowed_matrix(monkeypatch, env, url, host, ok):
    class Req:
        class client:
            pass

    Req.client.host = host
    monkeypatch.setenv("AGORA_ENV", env)
    monkeypatch.setenv("AGORA_PUBLIC_BASE_URL", url)
    get_settings.cache_clear()
    assert core_auth.dev_auth_allowed(Req()) is ok  # type: ignore[arg-type]
    get_settings.cache_clear()


def test_dev_tokens_off_without_flag(monkeypatch, client, make_user):
    u = make_user()
    assert client.get("/v1/account/me", headers=auth(u)).status_code == 200
    monkeypatch.setenv("AGORA_DEV_AUTH", "0")
    get_settings.cache_clear()
    assert client.get("/v1/account/me", headers=auth(u)).status_code == 401
    get_settings.cache_clear()


# ---- M6: create_all ----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("env,flag,expected", [("dev", "", False), ("production", "", False), ("test", "", True),
                                               ("dev", "1", True), ("test", "0", False)])
def test_create_all_only_for_tests_or_explicit(monkeypatch, env, flag, expected):
    monkeypatch.setenv("AGORA_ENV", env)
    monkeypatch.setenv("AGORA_DB_CREATE_ALL", flag)
    get_settings.cache_clear()
    assert core_db.create_all_enabled() is expected
    get_settings.cache_clear()


def test_pool_options_from_env(monkeypatch):
    monkeypatch.setenv("AGORA_DB_POOL_SIZE", "7")
    monkeypatch.setenv("AGORA_DB_MAX_OVERFLOW", "3")
    monkeypatch.setenv("AGORA_DB_POOL_TIMEOUT", "bad")
    opts = core_db.pool_options()
    assert opts["pool_size"] == 7 and opts["max_overflow"] == 3 and opts["pool_timeout"] == 10
