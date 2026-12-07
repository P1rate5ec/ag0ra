import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from agora.core.models import EventLog
from agora.modules.tripwire import api
from tests.conftest import auth


def test_switches_default_off(db):
    for name in api.SWITCHES:
        assert api.switch_on(db, name) is False
    api.require_off(db, "payments")  # no raise


def test_unknown_switch_raises(db):
    with pytest.raises(ValueError):
        api.switch_on(db, "payment")
    with pytest.raises(ValueError):
        api.set_switch(db, "nope", True, "x", "u1")


def test_set_switch_audits_and_notifies_admins(db, admin, make_user):
    make_user("Regular")
    api.set_switch(db, "exports", True, "suspected exfiltration", admin.id)
    assert api.switch_on(db, "exports") is True
    with pytest.raises(HTTPException) as exc:
        api.require_off(db, "exports")
    assert exc.value.status_code == 503 and exc.value.detail == "paused by operator"
    changed = db.execute(select(EventLog).where(EventLog.type == "tripwire.switch_changed")).scalars().all()
    assert changed[-1].payload["name"] == "exports" and changed[-1].payload["on"] is True
    notes = db.execute(select(EventLog).where(EventLog.type == "notify")).scalars().all()
    assert [n.payload["user_id"] for n in notes] == [admin.id]
    api.set_switch(db, "exports", False, "resolved", admin.id)
    assert api.switch_on(db, "exports") is False


def test_env_override_forces_on(db, monkeypatch):
    monkeypatch.setenv("AGORA_KILL_SWITCHES", "agents, payments,bogus")
    assert api.switch_on(db, "agents") and api.switch_on(db, "payments")
    assert not api.switch_on(db, "exports")


def test_env_override_works_when_db_unreachable(monkeypatch):
    class Broken:
        def execute(self, *a, **k):
            raise OperationalError("select", {}, Exception("db down"))

    assert api.switch_on(Broken(), "payments") is False  # type: ignore[arg-type]
    monkeypatch.setenv("AGORA_KILL_SWITCHES", "payments")
    assert api.switch_on(Broken(), "payments") is True  # type: ignore[arg-type]


def test_routes_need_admin_and_human(client, admin, make_user):
    user = make_user("U")
    bot = make_user("Bot", is_agent=True, is_admin=True)
    assert client.get("/v1/tripwire/switches", headers=auth(user)).status_code == 403
    assert client.get("/v1/tripwire/switches", headers=auth(bot)).status_code == 403
    assert client.get("/v1/tripwire/switches", headers=auth(bot, "admin")).status_code == 403
    body = {"on": True, "reason": "incident 42"}
    assert client.put("/v1/tripwire/switches/agents", json=body, headers=auth(user)).status_code == 403
    assert client.put("/v1/tripwire/switches/agents", json=body, headers=auth(bot)).status_code == 403
    r = client.put("/v1/tripwire/switches/agents", json=body, headers=auth(admin))
    assert r.status_code == 200 and r.json()["on"] is True and r.json()["set_by"] == admin.id
    assert client.put("/v1/tripwire/switches/nope", json=body, headers=auth(admin)).status_code == 404
    listed = {s["name"]: s for s in client.get("/v1/tripwire/switches", headers=auth(admin)).json()}
    assert set(listed) == set(api.SWITCHES) and listed["agents"]["on"] and not listed["payments"]["on"]
