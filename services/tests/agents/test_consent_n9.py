"""Third-pass audit N9 (PoCs F2, F3, F4 + the policy-switch finding): group AI sees only messages written after the
group allowed AI and only from senders who agreed; memory is per asker; intro drafts respect the recipient's choices;
approved drafts are screened and sent as the member. SQLite, fake LLM and fake chat bridge."""
from __future__ import annotations

import time

from agora.core import groups as core_groups
from agora.modules.agents import consent, personal
from agora.modules.agents import runtime as rt
from agora.modules.agents.models import AgentSettings, GroupAiWindow
from agora.modules.profile.models import Profile
from tests.agents.chat_helpers import post
from tests.conftest import auth


def _opt_in(db, *users):
    for u in users:
        rt.get_settings_row(db, u.id).ai_opt_in = True
    db.commit()


def _prompt(fake_llm) -> str:
    return fake_llm.calls[-1]["messages"][0]["content"]


def test_switching_a_humans_only_group_to_ai_is_forward_only_and_per_sender(client, db, make_user, chat, fake_llm):
    admin, alice, minor = make_user("Admin"), make_user("Alice"), make_user("Teen", adult_confirmed=False)
    g = core_groups.create_group(db, "Lab", admin.id, [alice.id, minor.id])  # humans_only by default
    db.commit()
    old = time.time() - 60
    post(chat, g.zulip_channel_id, "general", alice, "OLD-SECRET written under the humans-only promise", ts=old)
    r = client.put(f"/v1/groups/{g.id}/ai-policy", json={"ai_policy": "read"}, headers=auth(admin))
    assert r.status_code == 200, r.text
    win = db.query(GroupAiWindow).filter_by(group_id=g.id).one()
    assert win.policy == "read" and win.ai_since is not None
    from agora.modules.notifications.models import NotificationItem

    told = {n.user_id for n in db.query(NotificationItem).filter_by(kind="group.ai_policy")}
    assert {admin.id, alice.id, minor.id} <= told  # every member is told, with no message text
    _opt_in(db, alice)
    newer = time.time() + 1
    post(chat, g.zulip_channel_id, "general", alice, "NEW-OK from an opted-in member", ts=newer)
    post(chat, g.zulip_channel_id, "general", minor, "NEW-MINOR never opted in", ts=newer)
    assert client.post(f"/v1/agents/groups/{g.id}/assistant", json={"enabled": True}, headers=auth(admin)).status_code == 200
    fake_llm.responder = lambda s, m: "ok"
    assert client.post(f"/v1/agents/groups/{g.id}/ask", json={"text": "summarize", "topic": "general"},
                       headers=auth(admin)).status_code == 200
    prompt = _prompt(fake_llm)
    assert "NEW-OK" in prompt and "OLD-SECRET" not in prompt and "NEW-MINOR" not in prompt
    # back to humans-only: the window closes, nothing is readable
    client.put(f"/v1/groups/{g.id}/ai-policy", json={"ai_policy": "humans_only"}, headers=auth(admin))
    db.expire_all()
    assert consent.ai_visible(db, db.get(type(g), g.id), chat.get_messages(g.zulip_channel_id)) == []


def test_joining_an_ai_group_is_not_consent_only_the_opt_in_is(db, make_user, chat):
    """Review safety #5: members who joined after the group allowed AI used to count as consenting (a 13-17 member
    included). Now only an explicit ai_opt_in (or being an agent) lets AI see a member's messages."""
    owner, later = make_user("Owner"), make_user("Later")
    kid = make_user("Kid", age_checked=True, adult_confirmed=False)
    g = core_groups.create_group(db, "AI lab", owner.id, ai_policy="read")
    db.commit()
    core_groups.add_member(db, g.id, later.id)
    core_groups.add_member(db, g.id, kid.id)
    db.commit()
    post(chat, g.zulip_channel_id, None, owner, "from-owner")
    post(chat, g.zulip_channel_id, None, later, "from-later")
    post(chat, g.zulip_channel_id, None, kid, "from-kid")
    chat.send_channel_message(g.zulip_channel_id, None, "from-bridge-bot")  # no Agora author: left out
    chat.messages[g.zulip_channel_id].append({"id": "x", "sender_id": owner.zulip_user_id, "content": "no-ts",
                                              "timestamp": None, "topic": None})
    kept = [m["content"] for m in consent.ai_visible(db, g, chat.get_messages(g.zulip_channel_id))]
    assert kept == []  # before the fix: ["from-owner", "from-later", "from-kid"]
    _opt_in(db, owner, kid)
    kept = [m["content"] for m in consent.ai_visible(db, g, chat.get_messages(g.zulip_channel_id))]
    assert kept == ["from-owner", "from-kid"]


def test_private_question_never_reaches_another_members_answer(client, db, make_user, fake_llm):
    """PoC F3: shared per-group memory echoed Alice's private question into Bob's answer."""
    admin, alice, bob = make_user("Admin"), make_user("Alice"), make_user("Bob")
    g = core_groups.create_group(db, "Lab", admin.id, [alice.id, bob.id], ai_policy="read")
    db.commit()
    assert client.post(f"/v1/agents/groups/{g.id}/assistant", json={"enabled": True}, headers=auth(admin)).status_code == 200
    fake_llm.responder = lambda s, m: m[-1]["content"]
    r = client.post(f"/v1/agents/groups/{g.id}/ask", json={"text": "Is my unpublished result X=42 already known?"},
                    headers=auth(alice))
    assert r.status_code == 200
    r = client.post(f"/v1/agents/groups/{g.id}/ask", json={"text": "what did others ask you?"}, headers=auth(bob))
    assert r.status_code == 200 and "X=42" not in r.json()["answer"]
    r = client.post(f"/v1/agents/groups/{g.id}/ask", json={"text": "and what did I ask?"}, headers=auth(alice))
    assert "X=42" in r.json()["answer"]  # Alice's own thread still remembers her


def test_intro_note_does_not_send_a_non_opted_in_targets_profile(client, db, make_user, fake_llm):
    """PoC F2: the recipient never turned AI on, yet their private but AI-shareable bio went to the model."""
    a, target = make_user("Alice"), make_user("Target Real")
    db.add(Profile(user_id=target.id, display_name="Target Real", bio="SECRET unpublished CRISPR idea",
                   visibility={"bio": "private"}, agent_shareable={"bio": True}, onboarding={}))
    db.add(AgentSettings(user_id=a.id, ai_opt_in=True, shareable_fields=[], tiers={}))
    db.commit()
    fake_llm.responder = lambda s, m: m[-1]["content"]
    assert client.post("/v1/agents/personal", json={}, headers=auth(a)).status_code == 200
    r = client.post("/v1/agents/personal/drafts", json={"kind": "intro_note", "target_user_id": target.id,
                                                         "instructions": "say hi"}, headers=auth(a))
    assert r.status_code == 200 and "SECRET" not in r.json()["payload"]["text"]
    # Even after the target opts in, a field the requester may not see stays out.
    rt.get_settings_row(db, target.id).ai_opt_in = True
    db.commit()
    assert "SECRET" not in str(personal.recipient_profile(db, a.id, target.id))
    db.query(Profile).filter_by(user_id=target.id).one().visibility = {"bio": "public"}
    db.commit()
    assert "SECRET" in str(personal.recipient_profile(db, a.id, target.id))  # visible + shareable + opted in


def test_edited_approval_is_screened_and_sent_as_the_member(client, db, make_user, chat):
    """PoC F4: an approved AI draft could be edited to anything, skipped moderation and posted with no author."""
    adult, teen = make_user("Adult Real Name"), make_user("Teen")
    g = core_groups.create_group(db, "G", adult.id, [teen.id], ai_policy="read")
    _opt_in(db, adult)
    agent = personal.create_personal(db, adult.id)
    appr = personal._create_approval(db, agent, "post", {"text": "Hello team", "group_id": g.id, "topic": "general"})
    db.commit()
    bad = "Let's move to telegram, message me privately: @adultguy99 or email adult@example.com or call +1 555 123 4567"
    r = client.post(f"/v1/agents/approvals/{appr.id}/approve", json={"text": bad}, headers=auth(adult))
    assert r.status_code == 400
    assert chat.called("send_channel_message") == [] and chat.called("send_as_user") == []
    r = client.post(f"/v1/agents/approvals/{appr.id}/approve", json={"text": "Hello team, notes attached"},
                    headers=auth(adult))
    assert r.status_code == 200, r.text
    (args, _kw), = chat.called("send_as_user")
    assert args[0] == adult.zulip_user_id and "Hello team, notes attached" in args[2] and "drafted with AI" in args[2]
