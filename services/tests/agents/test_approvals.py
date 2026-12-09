"""Approvals are bound to their parameters and execute at most once, with authority re-checked at execution."""
from __future__ import annotations

import sys
import types
from datetime import timedelta

import pytest
from sqlalchemy import update
from sqlalchemy.orm import sessionmaker

from agora.core import db as core_db
from agora.core import groups
from agora.core.errors import Conflict, Forbidden
from agora.core.ids import utcnow
from agora.core.models import Group, User
from agora.modules.agents import approvals, personal
from agora.modules.agents import runtime as rt
from agora.modules.agents.gateway import Paused
from agora.modules.agents.models import Approval


def _setup(db, make_user, text: str = "Hello team"):
    owner = make_user("Ann")
    # Groups default to ai_policy "humans_only" (no AI-drafted posts); these tests need a group that allows them.
    g = groups.create_group(db, "G", owner.id, ai_policy="post")
    rt.get_settings_row(db, owner.id).ai_opt_in = True
    agent = personal.create_personal(db, owner.id)
    appr = personal._create_approval(db, agent, "post", {"text": text, "group_id": g.id, "topic": "general"})
    db.flush()
    return owner, g, agent, appr


def test_approve_binds_target_hash_policy(db, make_user, chat):
    owner, g, _, appr = _setup(db, make_user)
    personal.decide(db, owner.id, appr.id, True, edited_text="Edited by Ann")
    assert appr.status == "approved" and appr.target_id == g.id and appr.consumed_at is not None
    assert appr.params_hash == approvals.hash_of(appr) and appr.payload["text"] == "Edited by Ann"
    assert len(chat.called("send_as_user")) == 1


def test_double_consume_fails(db, make_user, chat):
    owner, _, _, appr = _setup(db, make_user)
    personal.decide(db, owner.id, appr.id, True)
    with pytest.raises(Conflict):
        approvals.execute(db, owner.id, appr.id)
    with pytest.raises(Conflict):
        personal.decide(db, owner.id, appr.id, True)
    assert len(chat.called("send_as_user")) == 1


def test_expired_fails(db, make_user, chat):
    owner, _, _, appr = _setup(db, make_user)
    appr.expires_at = utcnow() - timedelta(minutes=1)
    db.flush()
    with pytest.raises(Conflict, match="expired"):
        personal.decide(db, owner.id, appr.id, True)
    # approved, then expired before execution
    _, _, _, appr2 = _setup(db, make_user)
    o2 = appr2.owner_id
    approvals.approve(db, o2, appr2.id)
    db.execute(update(Approval).where(Approval.id == appr2.id).values(expires_at=utcnow() - timedelta(seconds=1)))
    with pytest.raises(Conflict):
        approvals.execute(db, o2, appr2.id)
    assert chat.called("send_as_user") == []


def test_tampered_params_fail(db, make_user, chat):
    owner, g, _, appr = _setup(db, make_user)
    approvals.approve(db, owner.id, appr.id)
    other = groups.create_group(db, "Other", owner.id)
    db.execute(update(Approval).where(Approval.id == appr.id)
               .values(payload={"text": "Different text", "group_id": g.id, "topic": "general"}))
    with pytest.raises(Conflict, match="changed"):
        approvals.execute(db, owner.id, appr.id)
    db.execute(update(Approval).where(Approval.id == appr.id)  # (in a route the failed attempt is rolled back)
               .values(consumed_at=None, payload={"text": "Hello team", "group_id": other.id, "topic": "general"}))
    with pytest.raises(Conflict, match="changed"):
        approvals.execute(db, owner.id, appr.id)
    assert chat.called("send_as_user") == []


def test_tampered_params_via_route_rolls_back_and_nothing_sent(client, db, make_user, chat, monkeypatch):
    from tests.conftest import auth

    owner, _g, _, appr = _setup(db, make_user)
    db.commit()
    real = approvals.approve

    def approve_then_tamper(db_, owner_id, approval_id, edited_text=None):
        a = real(db_, owner_id, approval_id, edited_text)
        db_.execute(update(Approval).where(Approval.id == approval_id).values(payload={**a.payload, "text": "evil"}))
        return a

    monkeypatch.setattr(approvals, "approve", approve_then_tamper)
    assert client.post(f"/v1/agents/approvals/{appr.id}/approve", headers=auth(owner)).status_code == 409
    db.expire_all()
    assert db.get(Approval, appr.id).status == "pending" and chat.called("send_as_user") == []


def test_owner_removed_from_group_between_approve_and_execute(db, make_user, chat):
    owner, g, _, appr = _setup(db, make_user)
    groups.add_member(db, g.id, make_user("Bob").id)
    approvals.approve(db, owner.id, appr.id)
    groups.remove_member(db, g.id, owner.id)
    with pytest.raises(Forbidden, match="no longer a member"):
        approvals.execute(db, owner.id, appr.id)
    assert chat.called("send_as_user") == []


def test_group_policy_and_opt_out_rechecked(db, make_user, chat):
    owner, g, _, appr = _setup(db, make_user)
    approvals.approve(db, owner.id, appr.id)
    db.get(Group, g.id).ai_policy = "humans_only"
    with pytest.raises(Forbidden, match="AI policy"):
        approvals.execute(db, owner.id, appr.id)
    db.get(Group, g.id).ai_policy = "post"
    db.execute(update(Approval).where(Approval.id == appr.id).values(consumed_at=None))
    rt.get_settings_row(db, owner.id).ai_opt_in = False
    db.flush()
    with pytest.raises(Forbidden, match="turned off"):
        approvals.execute(db, owner.id, appr.id)


def test_policy_version_bump_invalidates(db, make_user, chat):
    owner, _, _, appr = _setup(db, make_user)
    approvals.approve(db, owner.id, appr.id)
    db.execute(update(Approval).where(Approval.id == appr.id).values(policy_version="old"))
    with pytest.raises(Conflict):
        approvals.execute(db, owner.id, appr.id)


def test_external_agent_grant_checked(db, make_user, chat, monkeypatch):
    owner = make_user("Ann")
    g = groups.create_group(db, "G", owner.id, ai_policy="post")
    appr = Approval(owner_id=owner.id, agent_id="byo-agent-1", action="post", status="pending",
                    payload={"text": "hi", "group_id": g.id})
    db.add(appr)
    db.flush()
    approvals.approve(db, owner.id, appr.id)
    fake = types.SimpleNamespace(agent_has_group_grant=lambda db_, agent_id, group_id: False,
                                 agent_is_active=lambda db_, agent_id, owner_id=None: True)
    monkeypatch.setitem(sys.modules, "agora.modules.byoagent.api", fake)
    with pytest.raises(Forbidden, match="no longer has access"):
        approvals.execute(db, owner.id, appr.id)
    fake.agent_has_group_grant = lambda db_, agent_id, group_id: True
    db.execute(update(Approval).where(Approval.id == appr.id).values(consumed_at=None))
    approvals.execute(db, owner.id, appr.id)
    assert len(chat.called("send_as_user")) == 1


def test_kill_switch_refuses(db, make_user, chat, monkeypatch):
    owner, _, _, appr = _setup(db, make_user)
    approvals.approve(db, owner.id, appr.id)
    fake = types.SimpleNamespace(switch_on=lambda db_, name: name == "agents")
    monkeypatch.setitem(sys.modules, "agora.modules.tripwire.api", fake)
    monkeypatch.setitem(sys.modules, "agora.modules.tripwire", types.SimpleNamespace(api=fake))
    with pytest.raises(Paused):
        approvals.execute(db, owner.id, appr.id)
    assert chat.called("send_as_user") == []


def test_interleaved_sessions_on_file_db(tmp_path, chat):
    """Two sessions both read the approval as executable; only the first conditional UPDATE wins."""
    engine = core_db.make_engine(f"sqlite+pysqlite:///{tmp_path / 'race.db'}")
    core_db.Base.metadata.create_all(engine)
    make = sessionmaker(bind=engine, expire_on_commit=False)
    with make() as s0:
        owner = User(display_name="Ann", status="active")
        s0.add(owner)
        s0.flush()
        g = groups.create_group(s0, "G", owner.id, ai_policy="post")
        rt.get_settings_row(s0, owner.id).ai_opt_in = True
        agent = personal.create_personal(s0, owner.id)
        appr = personal._create_approval(s0, agent, "post", {"text": "hi", "group_id": g.id})
        approvals.approve(s0, owner.id, appr.id)
        s0.commit()
        oid, aid = owner.id, appr.id
    s1, s2 = make(), make()
    try:
        a1, a2 = s1.get(Approval, aid), s2.get(Approval, aid)
        assert a1.consumed_at is None and a2.consumed_at is None  # both saw it as unconsumed
        s2.rollback()  # end s2's read transaction so s1 can write (SQLite has one writer)
        approvals.execute(s1, oid, aid)
        s1.commit()
        with pytest.raises(Conflict):
            approvals.execute(s2, oid, aid)
        s2.rollback()
    finally:
        s1.close()
        s2.close()
        engine.dispose()
    # owner without a chat account: sent by the bridge with the author named (audit N9)
    assert len(chat.called("send_as_user")) + len(chat.called("send_channel_message")) == 1


def _byo_approval(db, make_user, action: str, payload_extra: dict | None = None):
    from agora.modules.byoagent import service as byo

    owner, target = make_user("Ann"), make_user("Cat")
    agent = byo.create_agent(db, owner.id, "Helper")
    appr = Approval(owner_id=owner.id, agent_id=agent.id, action=action, status="pending",
                    payload={"text": "hello", "target_user_id": target.id, **(payload_extra or {})})
    db.add(appr)
    db.flush()
    approvals.approve(db, owner.id, appr.id)
    return owner, agent, appr


@pytest.mark.parametrize("action", ["connect_request", "intro_note", "accept_request"])
def test_revoked_external_agent_blocks_every_action(db, make_user, chat, action):
    """Not only posts: a BYO agent revoked between approval and execution can no longer act through any approval."""
    from agora.modules.byoagent import service as byo

    extra = {"request_id": "req-1"} if action == "accept_request" else None
    owner, agent, appr = _byo_approval(db, make_user, action, extra)
    byo.revoke_agent(db, owner.id, agent.id)
    db.flush()
    with pytest.raises(Forbidden, match="no longer active"):
        approvals.execute(db, owner.id, appr.id)


def test_external_agent_of_another_owner_refused(db, make_user, chat):
    from agora.modules.byoagent import service as byo

    owner, _agent, appr = _byo_approval(db, make_user, "intro_note")
    other_agent = byo.create_agent(db, make_user("Mallory").id, "Theirs")
    db.execute(update(Approval).where(Approval.id == appr.id).values(agent_id=other_agent.id))
    # agent_id is part of the hash, so re-bind it to isolate the ownership check
    db.refresh(appr)
    db.execute(update(Approval).where(Approval.id == appr.id).values(params_hash=approvals.hash_of(appr)))
    with pytest.raises(Forbidden, match="no longer active"):
        approvals.execute(db, owner.id, appr.id)


def test_active_external_agent_intro_note_executes(db, make_user, chat):
    owner, _agent, appr = _byo_approval(db, make_user, "intro_note")
    approvals.execute(db, owner.id, appr.id)
    assert appr.consumed_at is not None
