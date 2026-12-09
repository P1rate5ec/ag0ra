"""Third-pass audit N15: every outbound or expensive path checks its kill switch. Table-driven: each row turns one
switch on (AGORA_KILL_SWITCHES, the break-glass path) and asserts the path does nothing. Before the fix, the export
rows and both bot webhook rows failed (exports and third-party bots kept running during an incident)."""
from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from agora.core import groups as core
from agora.modules.agents import gateway
from agora.modules.bots import webhook
from agora.modules.tripwire.api import exports_open
from tests.account import route_tiers
from tests.bots.test_bot_dm import dm_say
from tests.bots.test_bots import _register, say
from tests.byoagent.test_byoagent import mk, rpc
from tests.conftest import auth

# Routes that hand out a bulk copy of data but are exempt from the "exports" switch (none today).
EXPORT_EXEMPT: set[tuple[str, str]] = set()


@pytest.fixture(autouse=True)
def _every_module_running(monkeypatch):
    """Switch coverage includes paths of modules that are off at launch (bots, MCP, exports): they must be covered
    before a wave turns them on, so run them with every module on (also under AGORA_FEATURES_ENABLED=launch)."""
    monkeypatch.setenv("AGORA_FEATURES_ENABLED", "all")


def test_every_export_route_depends_on_the_exports_switch():
    rs = route_tiers.routes()
    exports = [r for r in rs if "export" in r.path]
    assert len(exports) >= 13
    missing = [(r.method, r.path) for r in exports if "exports_open" not in r.deps and (r.method, r.path) not in EXPORT_EXEMPT]
    assert not missing, missing
    assert exports_open.__name__ == "exports_open"


@pytest.fixture
def world(db, make_user):
    a, b = make_user("Ada"), make_user("Bo")
    g = core.create_group(db, "Stats club", a.id, [b.id], "Bayesian methods", ai_policy="post")
    db.commit()
    return SimpleNamespace(a=a, b=b, g=g)


@pytest.fixture
def hook():
    fake = webhook.FakeWebhookClient(reply={"reply": "hi"})
    webhook.set_webhook_client(fake)
    yield fake
    webhook.set_webhook_client(None)


def _account_export(client, db, world, hook) -> bool:
    return client.post("/v1/account/export", headers=auth(world.a)).status_code != 503


def _reputation_export(client, db, world, hook) -> bool:
    return client.get("/v1/reputation/me/export", headers=auth(world.a)).status_code != 503


def _group_bot_webhook(client, db, world, hook) -> bool:
    bot_id = _register(client, world.a, is_public=True).json()["id"]
    client.post(f"/v1/bots/groups/{world.g.id}", json={"bot_id": bot_id}, headers=auth(world.a))
    db.expire_all()
    say(db, world, world.b, "@helper what is a prior?")
    return bool(hook.sent)


def _dm_bot_webhook(client, db, world, hook) -> bool:
    bot_id = _register(client, world.a, is_public=True).json()["id"]
    cid = client.post(f"/v1/bots/{bot_id}/dm", headers=auth(world.b)).json()["conversation_id"]
    db.expire_all()
    dm_say(db, world.b, cid, "/help priors")
    return bool(hook.sent)


def _model_call(client, db, world, hook) -> bool:
    try:
        gateway.complete(db, purpose="test", system="s", messages=[{"role": "user", "content": "hi"}],
                         owner_id=world.a.id)
    except HTTPException as exc:
        return exc.status_code != 503
    return True


def _byoagent_mcp(client, db, world, hook) -> bool:
    import os

    switches = os.environ.pop("AGORA_KILL_SWITCHES")
    _a, t = mk(client, world.a)  # made while the switch is off
    os.environ["AGORA_KILL_SWITCHES"] = switches
    r = rpc(client, t["token"], "tools/list")
    return r.status_code == 200 and "error" not in r.json()


CASES: list[tuple[str, str, Callable[..., bool]]] = [
    ("exports", "account export", _account_export),
    ("exports", "module export route", _reputation_export),
    ("agents", "third-party bot webhook (group)", _group_bot_webhook),
    ("agents", "third-party bot webhook (DM)", _dm_bot_webhook),
    ("agents", "model call (agents gateway)", _model_call),
    ("agents", "Connect-your-AI MCP", _byoagent_mcp),
]


@pytest.mark.parametrize("switch,name,run", CASES, ids=[c[1] for c in CASES])
def test_path_runs_when_off_and_stops_when_on(switch, name, run, client, db, world, hook, monkeypatch):
    monkeypatch.setenv("AGORA_KILL_SWITCHES", switch)
    assert run(client, db, world, hook) is False, f"{name} kept running with the {switch!r} switch on"


@pytest.mark.parametrize("name,run", [(c[1], c[2]) for c in CASES if c[1] != "Connect-your-AI MCP"],
                         ids=[c[1] for c in CASES if c[1] != "Connect-your-AI MCP"])
def test_path_runs_when_switch_is_off(name, run, client, db, world, hook):
    assert run(client, db, world, hook) is True, f"{name} did not run with every switch off"
