"""Chat engine realm safety settings (audit C3): evaluate, idempotent apply, start gate, worker job, staff route."""
import base64
from dataclasses import dataclass, field

import httpx
import pytest
from sqlalchemy import select

from agora.core.bridge import FakeChatBridge
from agora.core.config import get_settings
from agora.core.models import EventLog
from agora.modules.bridge import realm_policy as rp
from agora.modules.bridge.zulip_client import ZulipBridge
from agora.modules.notifications.models import NotificationItem
from tests.conftest import auth


@dataclass
class Engine:
    """Stands for a real engine (the start gate and job skip the in-memory fake): delegates to a FakeChatBridge."""
    fake: FakeChatBridge = field(default_factory=FakeChatBridge)
    refuse_updates: bool = False

    def realm_state(self, keys):
        return self.fake.realm_state(keys)

    def update_realm(self, changes):
        if self.refuse_updates:
            raise RuntimeError("must be an organization owner")
        self.fake.update_realm(changes)

    def delete_message(self, message_id):
        self.fake.delete_message(message_id)


@pytest.fixture
def engine(monkeypatch):
    e = Engine()
    monkeypatch.setattr("agora.core.bridge._chat", e)
    return e


@pytest.fixture
def production(monkeypatch):
    monkeypatch.setattr(type(get_settings()), "is_production", property(lambda self: True))


def test_fresh_engine_is_open_and_names_the_dm_and_join_settings():
    res = rp.check(FakeChatBridge())
    assert res.status == "open" and not res.ok
    for k in ("direct_message_initiator_group", "direct_message_permission_group", "invite_required",
              "can_invite_users_group", "can_create_private_channel_group", "can_add_subscribers_group"):
        assert k in res.problems
    assert "enable_spectator_access" not in res.problems  # already off on a fresh engine
    assert res.warnings == []  # the bridge bot is an administrator


def test_ensure_applies_once_and_is_idempotent():
    chat = FakeChatBridge()
    res = rp.ensure(chat)
    assert res.status == "ok" and "direct_message_initiator_group" in res.applied
    admins = next(g["id"] for g in chat.realm_groups if g["name"] == "role:administrators")
    sent = chat.called("update_realm")[0][0][0]
    assert sent["direct_message_permission_group"] == {"new": admins} and sent["invite_required"] is True
    assert "create_multiuse_invite_group" not in sent  # already safe: not touched
    again = rp.ensure(chat)
    assert again.status == "ok" and again.applied == [] and len(chat.called("update_realm")) == 1


def test_group_values_safe_only_for_admin_owner_nobody_and_admin_members():
    safe_groups, safe_users = {2, 3, 8}, {900, 5}
    assert rp.value_is_safe(3, safe_groups, safe_users)
    assert not rp.value_is_safe(6, safe_groups, safe_users)  # role:members
    assert rp.value_is_safe({"direct_members": [900], "direct_subgroups": [3]}, safe_groups, safe_users)
    assert not rp.value_is_safe({"direct_members": [41], "direct_subgroups": [3]}, safe_groups, safe_users)
    assert not rp.value_is_safe({"direct_members": [], "direct_subgroups": [6]}, safe_groups, safe_users)
    assert not rp.value_is_safe(None, safe_groups, safe_users) and not rp.value_is_safe(True, safe_groups, safe_users)


def test_bridge_bot_not_admin_is_a_warning():
    chat = FakeChatBridge(realm_bot_id=901)
    state = chat.realm_state(rp.KEYS)
    for g in state["groups"]:
        g["members"] = [m for m in g["members"] if m != 901]
    assert any("not a realm administrator" in w for w in rp.evaluate(state).warnings)


def test_start_gate_skips_the_fake():
    assert rp.startup_gate("api", FakeChatBridge()).status == "not_applicable"


def test_start_gate_applies_then_starts(engine, production):
    assert rp.startup_gate("api").status == "ok"
    assert engine.fake.realm["direct_message_initiator_group"] == 3


def test_start_gate_refuses_production_when_realm_stays_open(engine, production, monkeypatch):
    engine.refuse_updates = True
    with pytest.raises(rp.ChatRealmOpen, match="direct_message_initiator_group"):
        rp.startup_gate("api")
    monkeypatch.setenv("AGORA_CHAT_SAFETY_ENFORCE", "warn")
    assert rp.startup_gate("api").status == "open"  # downgraded for the first bootstrap only


def test_start_gate_outside_production_only_logs(engine):
    engine.refuse_updates = True
    assert rp.startup_gate("worker").status == "open"


def test_start_gate_check_only_mode(engine, production, monkeypatch):
    monkeypatch.setenv("AGORA_ZULIP_REALM_APPLY", "0")
    with pytest.raises(rp.ChatRealmOpen):
        rp.startup_gate("api")
    assert engine.fake.called("update_realm") == []


def test_unreachable_engine_does_not_stop_start(engine, production):
    engine.fake.realm_unreachable = True
    assert rp.startup_gate("api").status == "unreachable"


def test_app_lifespan_runs_the_gate(engine, production, monkeypatch):
    from agora.main import chat_safety_gate

    engine.refuse_updates = True
    with pytest.raises(RuntimeError):
        chat_safety_gate("api")


def test_job_reapplies_drift_and_notifies_admins(db, engine, make_user):
    admin, _member = make_user("Admin", is_admin=True), make_user("Member")
    assert rp.job(db) == "reapplied"  # first run on a fresh engine counts as drift
    engine.fake.realm["direct_message_permission_group"] = 7  # an upgrade reset it to "everyone"
    assert rp.job(db) == "reapplied" and engine.fake.realm["direct_message_permission_group"] == 3
    assert rp.job(db) == "ok"
    notes = list(db.execute(select(NotificationItem).where(NotificationItem.kind == "chat_safety")).scalars())
    assert {n.user_id for n in notes} == {admin.id} and len(notes) == 2
    assert db.execute(select(EventLog).where(EventLog.type == "bridge.chat_safety")).first()


def test_job_alerts_once_when_open_or_unreachable(db, engine, make_user):
    make_user("Admin", is_admin=True)
    engine.refuse_updates = True
    assert rp.job(db) == "open" and rp.job(db) == "open"
    engine.fake.realm_unreachable = True
    assert rp.job(db) == "unreachable" and rp.job(db) == "unreachable"
    kinds = [n.title for n in db.execute(select(NotificationItem).where(NotificationItem.kind == "chat_safety")).scalars()]
    assert len(kinds) == 2


def test_job_is_registered():
    from agora.modules.bridge.jobs import PERIODIC_JOBS

    assert ("bridge.chat_realm_policy", rp.job, 300) in PERIODIC_JOBS


def test_staff_route(client, make_user, engine):
    admin, member = make_user("Admin", is_admin=True), make_user("Member")
    assert client.get("/v1/bridge/chat-safety", headers=auth(member)).status_code == 403
    r = client.get("/v1/bridge/chat-safety", headers=auth(admin))
    assert r.status_code == 200 and r.json()["ok"] is False and r.json()["status"] == "open"
    assert client.post("/v1/bridge/chat-safety/apply", headers=auth(member)).status_code == 403
    assert client.post("/v1/bridge/chat-safety/apply", headers=auth(admin)).json()["status"] == "ok"
    assert client.get("/v1/bridge/chat-safety", headers=auth(admin)).json()["ok"] is True


# ---- the real client's HTTP shape (MockTransport; not a real engine)
def _zulip(handler):
    return ZulipBridge("https://chat.test", "bridge-bot@z", "k", transport=httpx.MockTransport(handler),
                       admin_auth=("owner@z", "ok"))


def test_zulip_realm_state_reads_register_and_deletes_queue():
    seen = []

    def handler(req: httpx.Request):
        seen.append((req.method, req.url.path, req.content.decode()))
        if req.url.path.endswith("/users/me"):
            return httpx.Response(200, json={"result": "success", "user_id": 900})
        if req.url.path.endswith("/register"):
            return httpx.Response(200, json={
                "result": "success", "queue_id": "q1", "realm_direct_message_initiator_group": 6,
                "realm_invite_required": False,
                "realm_user_groups": [{"id": 3, "name": "role:administrators", "members": [900], "direct_subgroup_ids": [2]}]})
        return httpx.Response(200, json={"result": "success"})

    st = _zulip(handler).realm_state(["direct_message_initiator_group", "invite_required"])
    assert st["settings"] == {"direct_message_initiator_group": 6, "invite_required": False}
    assert st["groups"][0]["name"] == "role:administrators" and st["bot_user_id"] == 900
    reg = next(c for c in seen if c[1].endswith("/register"))
    assert "fetch_event_types" in reg[2] and ("DELETE", "/api/v1/events", "") in seen


def test_zulip_update_realm_uses_admin_key_and_falls_back_to_bare_ids():
    sent = []

    def handler(req: httpx.Request):
        if req.method == "PATCH":
            sent.append((req.headers["authorization"], req.content.decode()))
            if "%22new%22" in req.content.decode():  # an old server refuses {"new": ...}
                return httpx.Response(400, json={"result": "error", "msg": "Invalid"})
        return httpx.Response(200, json={"result": "success"})

    z = _zulip(handler)
    chat = Engine()
    chat.update_realm = z.update_realm  # type: ignore[method-assign]
    rp.ensure(chat)  # fake supplies the state; the PATCH goes through the real client
    assert len(sent) == 2  # {"new": id} refused, then bare ids
    assert "direct_message_initiator_group=3" in sent[1][1] and "invite_required=true" in sent[1][1]
    assert base64.b64decode(sent[0][0].split()[1]).decode().startswith("owner@z:")
