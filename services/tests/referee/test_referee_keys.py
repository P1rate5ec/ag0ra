"""Envelope encryption with keys outside the app DB, and cryptographic erasure (security lane 7)."""
import base64
import sys
import types

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from agora.core import crypto
from agora.core.config import Settings
from agora.modules.referee import api, keys, runner, service
from agora.modules.referee.models import RefereeSecret

Q = ["Do our ideas overlap?"]


def U(u):
    return {"kind": "user", "id": u.id}


@pytest.fixture(autouse=True)
def _reset():
    runner.set_runner(None)
    yield
    runner.set_runner(None)
    crypto.set_key_service(None)


def _services(tmp_path):
    return [crypto.InMemoryKeyService(), crypto.LocalFileKeyService(str(tmp_path / "keys")),
            crypto.VaultTransitKeyService(crypto.FakeVaultTransport(), "test-token")]


def test_key_service_roundtrip_and_destroy(tmp_path):
    for ks in _services(tmp_path):
        kid = ks.create_key()
        dek = b"\x01" * 32
        w = ks.wrap(kid, dek, b"aad")
        assert dek not in w.encode() and ks.unwrap(kid, w, b"aad") == dek
        with pytest.raises(crypto.KeyServiceError):
            ks.unwrap(kid, w, b"other aad")  # bound to its record
        ks.destroy(kid)
        ks.destroy(kid)  # idempotent
        with pytest.raises(crypto.KeyDestroyed):
            ks.unwrap(kid, w, b"aad")
        with pytest.raises(crypto.KeyServiceError):
            ks.wrap("../etc/passwd", dek, b"")  # key ids are validated


def test_local_file_keys_are_private_files(tmp_path):
    ks = crypto.LocalFileKeyService(str(tmp_path / "keys"))
    kid = ks.create_key()
    p = tmp_path / "keys" / f"{kid}.key"
    assert p.stat().st_mode & 0o777 == 0o600 and (tmp_path / "keys").stat().st_mode & 0o777 == 0o700
    ks.destroy(kid)
    assert not p.exists()


def _flow_until_side_a(db, make_user):
    a, b = make_user("A"), make_user("B")
    sid = api.propose_session(db, a.id, U(a), U(b), Q)["session_id"]
    service.approve(db, sid, b.id, 1)
    service.submit_secret(db, sid, a.id, "Alpha secret: lattice trick for protein folding")
    db.flush()
    return a, b, sid


def _row_copy(db, sid, side):
    s = service.get_session(db, sid)
    x = db.query(RefereeSecret).filter_by(session_id=sid, side=side).one()
    return {"key_ref": s.key_ref, "session_key": s.session_key, "session_id": sid, "side": side, "ciphertext": x.ciphertext,
                "nonce": x.nonce, "wrapped_dek": x.wrapped_dek}


def test_saved_copy_of_ciphertext_is_unreadable_after_erasure(db, make_user, tmp_path, fake_llm):
    ks = crypto.LocalFileKeyService(str(tmp_path / "keys"))
    crypto.set_key_service(ks)
    _a, b, sid = _flow_until_side_a(db, make_user)
    backup = _row_copy(db, sid, "a")  # what a DB backup taken now would contain
    assert backup["session_key"] is None and backup["key_ref"] and backup["wrapped_dek"]
    assert keys.decrypt_row(**backup).startswith("Alpha secret")  # readable while the key exists
    fake_llm.responses.append('{"q1": "yes"}')
    service.submit_secret(db, sid, b.id, "Beta secret: lattice trick")
    s = service.get_session(db, sid)
    assert s.status == "done" and s.key_destroyed_at is not None
    assert not list((tmp_path / "keys").iterdir())  # key file gone
    x = db.query(RefereeSecret).filter_by(session_id=sid, side="a").one()
    assert x.ciphertext is None and x.nonce is None and x.wrapped_dek is None
    with pytest.raises(crypto.KeyDestroyed):
        keys.decrypt_row(**backup)  # the backed-up row is now noise


def test_database_alone_cannot_decrypt(db, make_user, tmp_path):
    ks = crypto.LocalFileKeyService(str(tmp_path / "keys"))
    crypto.set_key_service(ks)
    _a, _b, sid = _flow_until_side_a(db, make_user)
    copy = _row_copy(db, sid, "a")
    kek = (tmp_path / "keys" / f"{copy['key_ref']}.key").read_bytes()
    # no key material anywhere in the referee tables (raw dump of every column)
    dump = ""
    for t in ("referee_sessions", "referee_secrets", "referee_audit"):
        dump += str(db.execute(text(f"SELECT * FROM {t}")).fetchall())
    for form in (base64.b64encode(kek).decode(), kek.hex(), base64.urlsafe_b64encode(kek).decode()):
        assert form not in dump
    # an attacker with the DB but another (empty) key store gets nothing
    for other in (crypto.InMemoryKeyService(), crypto.LocalFileKeyService(str(tmp_path / "elsewhere"))):
        crypto.set_key_service(other)
        with pytest.raises(crypto.KeyDestroyed):
            keys.decrypt_row(**copy)


class FlakyKeyService(crypto.InMemoryKeyService):
    broken: bool = True

    def destroy(self, key_id: str) -> None:
        if self.broken:
            raise crypto.KeyServiceError("unreachable")
        super().destroy(key_id)


def test_key_service_outage_still_clears_columns_and_retries(db, make_user, fake_llm):
    ks = FlakyKeyService()
    crypto.set_key_service(ks)
    _a, b, sid = _flow_until_side_a(db, make_user)
    backup = _row_copy(db, sid, "a")
    fake_llm.responses.append('{"q1": "no"}')
    service.submit_secret(db, sid, b.id, "Beta secret")
    s = service.get_session(db, sid)
    assert s.status == "done" and s.erased_at and s.key_destroyed_at is None
    assert db.query(RefereeSecret).filter_by(session_id=sid, side="a").one().ciphertext is None
    assert api.destroy_pending_keys(db) == 0  # still down
    ks.broken = False
    assert api.destroy_pending_keys(db) == 1
    assert service.get_session(db, sid).key_destroyed_at is not None
    with pytest.raises(crypto.KeyDestroyed):
        keys.decrypt_row(**backup)
    assert api.destroy_pending_keys(db) == 0


def test_cancel_destroys_key(db, make_user):
    crypto.set_key_service(ks := crypto.InMemoryKeyService())
    _a, b, sid = _flow_until_side_a(db, make_user)
    service.cancel(db, sid, b.id)
    assert not ks.keys and service.get_session(db, sid).key_destroyed_at is not None


def test_run_check_uses_key_service(db, make_user, fake_llm):
    crypto.set_key_service(ks := crypto.InMemoryKeyService())
    a, b = make_user(), make_user()
    fake_llm.responses.append('{"q1": "yes"}')
    r = api.run_check(db, U(a), U(b), Q, "secret a", "secret b", a.id, "escrow", "deal-1")
    s = service.get_session(db, r["session_id"])
    assert s.session_key is None and s.key_ref and s.key_destroyed_at and not ks.keys


def test_legacy_in_db_key_sessions_still_work(db, make_user, fake_llm):
    a, b, sid = _flow_until_side_a(db, make_user)
    s = service.get_session(db, sid)
    db.query(RefereeSecret).filter_by(session_id=sid).delete()
    s.key_ref, s.session_key = None, base64.b64encode(b"\x02" * 32).decode()  # a row from before the migration
    service.submit_secret(db, sid, a.id, "legacy a")
    assert keys.decrypt(s, db.query(RefereeSecret).filter_by(session_id=sid).one()) == "legacy a"
    fake_llm.responses.append('{"q1": "yes"}')
    service.submit_secret(db, sid, b.id, "legacy b")
    assert service.get_session(db, sid).session_key is None


def test_execution_kill_switch_refuses_run_without_erasing(db, make_user, monkeypatch):
    tw = types.ModuleType("agora.modules.tripwire.api")
    tw.switch_on = lambda db, name: name == "execution"  # type: ignore[attr-defined]
    pkg = types.ModuleType("agora.modules.tripwire")
    pkg.api = tw  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "agora.modules.tripwire", pkg)
    monkeypatch.setitem(sys.modules, "agora.modules.tripwire.api", tw)
    a, b, sid = _flow_until_side_a(db, make_user)
    with pytest.raises(HTTPException) as e:
        service.submit_secret(db, sid, b.id, "Beta")
    assert e.value.status_code == 503 and e.value.detail == "paused by operator"
    with pytest.raises(HTTPException) as e:
        api.run_check(db, U(a), U(b), Q, "x", "y", a.id, "escrow", "deal-2")
    assert e.value.status_code == 503


def _prod(**kw) -> Settings:
    return Settings(env="production", **kw)


def test_production_refuses_dev_key_service():
    for kw in ({}, {"key_service": "memory"}, {"key_service": "local_file"},
               {"key_service": "vault_transit", "vault_addr": "https://vault.internal"}):
        assert any("KEY" in p or "VAULT" in p for p in _prod(**kw).problems()), kw
    for kw in ({"key_service": "vault_transit", "vault_addr": "https://vault.internal", "vault_token": "t"},
               {"key_dir": "/var/lib/agora-keys"}):
        assert not any("KEY_SERVICE" in p or "KEY_DIR" in p or "VAULT" in p for p in _prod(**kw).problems()), kw


def test_create_app_refuses_production_with_dev_key_service(monkeypatch):
    from agora.core import config
    from agora.main import create_app

    monkeypatch.setenv("AGORA_ENV", "production")
    monkeypatch.setenv("AGORA_KEY_SERVICE", "memory")
    config.get_settings.cache_clear()
    try:
        with pytest.raises(RuntimeError, match="in-memory key service"):
            create_app()
    finally:
        monkeypatch.undo()
        config.get_settings.cache_clear()


def test_build_key_service_refuses_memory_in_production(monkeypatch):
    from agora.core import config

    monkeypatch.setenv("AGORA_ENV", "production")
    config.get_settings.cache_clear()
    try:
        with pytest.raises(crypto.KeyServiceError):
            crypto.build_key_service()
    finally:
        monkeypatch.undo()
        config.get_settings.cache_clear()
