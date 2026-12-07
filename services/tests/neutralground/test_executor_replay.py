"""Execution worker replay protection survives restarts (start-time floor on iat, optional persisted job ids), and the
API refuses a plaintext executor URL in production unless explicitly allowed for an internal mTLS/WireGuard link."""
from __future__ import annotations

import pytest

from agora.modules.neutralground import jobspec
from agora.modules.neutralground.executor_worker import ExecutionWorker
from agora.modules.neutralground.remote import ALLOW_HTTP_ENV, HttpExecutorTransport, RemoteGroundError

IMAGE = "python@sha256:" + "a" * 64


class Ground:
    def destroy(self, ref: str) -> dict:
        return {"destroyed": ref}


@pytest.fixture
def keys():
    return jobspec.generate_keypair()


def _worker(pub: str, t: float, **kw) -> ExecutionWorker:
    return ExecutionWorker(Ground(), pub, IMAGE, clock=lambda: t, **kw)


def test_envelope_from_before_a_restart_is_refused(keys):
    priv, pub = keys
    t0 = 2_000_000_000
    env = jobspec.sign("destroy", {"ref": "r1"}, priv, 300, now=t0)
    assert _worker(pub, t0).handle(env)["ok"]
    restarted = _worker(pub, t0 + 120)  # restarted 2 min later; the envelope is still within its 5-min TTL
    out = restarted.handle(env)
    assert out == {"ok": False, "error": "refused: envelope issued before this worker started"}
    fresh = jobspec.sign("destroy", {"ref": "r2"}, priv, 300, now=t0 + 121)
    assert restarted.handle(fresh)["ok"]


def test_small_clock_skew_after_start_is_tolerated(keys):
    priv, pub = keys
    t0 = 2_000_000_000
    env = jobspec.sign("destroy", {"ref": "r"}, priv, 300, now=t0 - jobspec.CLOCK_SKEW_S + 5)  # API clock a bit behind
    assert _worker(pub, t0).handle(env)["ok"]


def test_persisted_job_ids_survive_restart(keys, tmp_path):
    priv, pub = keys
    t0 = 2_000_000_000
    state = str(tmp_path / "state")
    env = jobspec.sign("destroy", {"ref": "r"}, priv, 300, now=t0)
    assert _worker(pub, t0, state_dir=state).handle(env)["ok"]
    # restart, and (worst case) its start-time floor would not catch the envelope: the persisted id still does
    again = _worker(pub, t0 + 1, state_dir=state, started_at=float(t0 - 1000))
    assert again.handle(env) == {"ok": False, "error": "refused: envelope already used"}
    # expired ids are compacted away on the next start
    later = _worker(pub, t0 + 10_000, state_dir=state)
    assert later.seen == {} and (tmp_path / "state" / ExecutionWorker.SEEN_FILE).read_text() == ""


def test_torn_state_line_is_ignored(keys, tmp_path):
    _, pub = keys
    (tmp_path / ExecutionWorker.SEEN_FILE).write_text('{"j": "job_a", "e": 9999999999}\n{"j": "job_b", "e"')
    w = _worker(pub, 2_000_000_000, state_dir=str(tmp_path))
    assert w.seen == {"job_a": 9999999999}


@pytest.mark.parametrize("url,prod,allow,ok", [
    ("https://exec.internal:8790", True, False, True),
    ("http://exec.internal:8790", True, False, False),
    ("http://10.8.0.2:8790", True, True, True),  # internal WireGuard/mTLS link, explicitly allowed
    ("http://127.0.0.1:8790", False, False, True),  # dev
    ("ftp://exec.internal", False, True, False),
    ("exec.internal:8790", True, True, False),
])
def test_executor_url_scheme(monkeypatch, url, prod, allow, ok):
    if allow:
        monkeypatch.setenv(ALLOW_HTTP_ENV, "1")
    else:
        monkeypatch.delenv(ALLOW_HTTP_ENV, raising=False)
    if ok:
        assert HttpExecutorTransport(url, production=prod).url == url
    else:
        with pytest.raises(RemoteGroundError):
            HttpExecutorTransport(url, production=prod)


def test_production_read_from_settings(monkeypatch):
    from agora.core.config import get_settings

    monkeypatch.delenv(ALLOW_HTTP_ENV, raising=False)
    monkeypatch.setenv("AGORA_ENV", "production")
    get_settings.cache_clear()
    try:
        with pytest.raises(RemoteGroundError):
            HttpExecutorTransport("http://exec.internal:8790")
    finally:
        monkeypatch.delenv("AGORA_ENV")
        get_settings.cache_clear()
