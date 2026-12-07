"""The Zulip chat bridge against a real Zulip (docker-zulip 11.6 in the live-local harness, see docs/DEFECTS.md
LIVE-008). Skipped unless AGORA_LIVE_ZULIP_URL, AGORA_LIVE_ZULIP_BOT_EMAIL and AGORA_LIVE_ZULIP_BOT_KEY are set
(scripts/live_local.sh sets them from infra/live-local/zulip/bootstrap.sh)."""
from __future__ import annotations

import os
import secrets

import httpx
import pytest

from agora.modules.bridge.http import BridgeError
from agora.modules.bridge.zulip_client import ZulipBridge

URL = os.environ.get("AGORA_LIVE_ZULIP_URL", "")
BOT_EMAIL = os.environ.get("AGORA_LIVE_ZULIP_BOT_EMAIL", "")
BOT_KEY = os.environ.get("AGORA_LIVE_ZULIP_BOT_KEY", "")
# A human realm admin: Zulip refuses bot credentials on /bots, so create_bot needs one (LIVE-010).
ADMIN = (os.environ.get("AGORA_LIVE_ZULIP_ADMIN_EMAIL", ""), os.environ.get("AGORA_LIVE_ZULIP_ADMIN_KEY", ""))
pytestmark = pytest.mark.skipif(not (URL and BOT_EMAIL and BOT_KEY), reason="needs a live Zulip (scripts/live_local.sh)")


@pytest.fixture
def bridge() -> ZulipBridge:
    return ZulipBridge(URL, BOT_EMAIL, BOT_KEY, admin_auth=ADMIN)


def _person(bridge: ZulipBridge, name: str) -> str:
    tag = secrets.token_hex(3)
    return bridge.create_user(f"{name.lower()}-{tag}@agora-test.example", f"{name} {tag}")


def _user(bridge: ZulipBridge, user_id: str) -> dict:
    return bridge._call("GET", f"/users/{user_id}")["user"]


def _subscribers(bridge: ZulipBridge, channel_id: str) -> set[str]:
    return {str(i) for i in bridge._call("GET", f"/streams/{channel_id}/members")["subscribers"]}


def test_create_user_is_retry_safe_and_profile_updates(bridge):
    email = f"carol-{secrets.token_hex(3)}@agora-test.example"
    uid = bridge.create_user(email, "Carol C.")
    assert bridge.create_user(email, "Carol C.") == uid  # second call finds the existing account
    bridge.update_profile(uid, {"display_name": "Carol Renamed"})
    assert _user(bridge, uid)["full_name"] == "Carol Renamed"


def test_private_channel_membership_messages_and_delete(bridge):
    alice, bob, dan = (_person(bridge, n) for n in ("Alice", "Bob", "Dan"))
    name = f"agora-group-{secrets.token_hex(3)}"
    cid = bridge.create_private_channel(name, [alice, bob], description="Group study test")
    stream = bridge._call("GET", f"/streams/{cid}")["stream"]
    assert stream["name"] == name and stream["invite_only"] is True
    assert {alice, bob} <= _subscribers(bridge, cid)

    bridge.add_channel_members(cid, [dan])
    assert dan in _subscribers(bridge, cid)
    bridge.remove_channel_members(cid, [dan])
    assert dan not in _subscribers(bridge, cid)

    mid = bridge.send_channel_message(cid, "intro", "Hello group")
    as_alice = bridge.send_as_user(alice, cid, "Hi from Alice", topic="intro")
    msgs = bridge.get_messages(cid, topic="intro")
    by_id = {m["id"]: m for m in msgs}
    assert by_id[mid]["content"] == "Hello group" and by_id[mid]["topic"] == "intro"
    assert "Hi from Alice" in by_id[as_alice]["content"]  # no per-user key: posted by the bridge, author named

    bridge.delete_message(mid)
    assert mid not in {m["id"] for m in bridge.get_messages(cid, topic="intro")}
    bridge.delete_message(mid)  # deleting twice is harmless


def test_direct_messages(bridge):
    alice, bob = _person(bridge, "Alice"), _person(bridge, "Bob")
    conv = bridge.open_dm([alice, bob], "Welcome, you two")
    assert conv == "dm:" + ",".join(sorted([alice, bob, bridge._my_id()], key=int))
    mid = bridge.send_dm(conv, "Second message")
    contents = [m["content"] for m in bridge.get_messages(conv)]
    assert "Welcome, you two" in contents and "Second message" in contents
    assert mid in {m["id"] for m in bridge.get_messages(conv)}


def test_bots_cannot_create_bots(bridge):
    """Zulip policy (LIVE-010): /bots is human-only, so the bridge bot alone cannot create agent bots."""
    alone = ZulipBridge(URL, BOT_EMAIL, BOT_KEY)
    with pytest.raises(BridgeError, match="does not accept bot requests"):
        alone.create_bot(None, "Nope", f"nope-{secrets.token_hex(3)}")


def test_agent_bot_posts_as_itself(bridge):
    if not all(ADMIN):
        pytest.skip("needs AGORA_LIVE_ZULIP_ADMIN_EMAIL / AGORA_LIVE_ZULIP_ADMIN_KEY")
    alice = _person(bridge, "Alice")
    tag = secrets.token_hex(3)
    bot = bridge.create_bot(alice, f"Agent {tag}", f"agent-{tag}")
    assert bot["user_id"] and bot["api_key"] and bot["email"]
    owner = bridge._call("GET", f"/users/{bot['user_id']}")["user"].get("bot_owner_id")
    assert str(owner) == alice

    cid = bridge.create_private_channel(f"agora-agents-{tag}", [alice, bot["user_id"]])
    mid = bridge.send_channel_message(cid, "agents", "I am an agent", as_bot=bot["user_id"])
    msg = next(m for m in bridge.get_messages(cid, topic="agents") if m["id"] == mid)
    assert msg["sender_id"] == bot["user_id"] and msg["content"] == "I am an agent"

    # A fresh bridge process learns the key from storage through register_bot_key.
    other = ZulipBridge(URL, BOT_EMAIL, BOT_KEY)
    other.register_bot_key(bot["user_id"], bot["email"], bot["api_key"])
    # The agent must be a participant: Zulip adds the sender to the recipients, so a bot posting into a DM it is
    # not part of lands in a different, larger group DM (LIVE-012).
    conv = other.open_dm([alice, bot["user_id"]], "dm from the bridge")
    dm_id = other.send_dm(conv, "dm from the agent", as_bot=bot["email"])
    assert next(m for m in other.get_messages(conv) if m["id"] == dm_id)["sender_id"] == bot["user_id"]


def test_unknown_bot_is_labelled(bridge):
    alice = _person(bridge, "Alice")
    cid = bridge.create_private_channel(f"agora-label-{secrets.token_hex(3)}", [alice])
    mid = bridge.send_channel_message(cid, "t", "unlabelled?", as_bot="agent-unknown")
    msg = next(m for m in bridge.get_messages(cid) if m["id"] == mid)
    assert msg["content"].startswith("**[agent-unknown]**") and msg["sender_id"] == bridge._my_id()


def test_deactivate_and_reactivate(bridge):
    uid = _person(bridge, "Erin")
    bridge.deactivate_user(uid)
    assert _user(bridge, uid)["is_active"] is False
    bridge.deactivate_user(uid)  # idempotent
    bridge.reactivate_user(uid)
    assert _user(bridge, uid)["is_active"] is True
    bridge.reactivate_user(uid)  # idempotent


def test_set_muted_is_a_noop_without_user_key(bridge):
    alice, bob = _person(bridge, "Alice"), _person(bridge, "Bob")
    bridge.set_muted(alice, bob, True)  # documented no-op; blocks are enforced in Agora


def test_bridge_errors_do_not_leak_credentials(bridge):
    bad = ZulipBridge(URL, BOT_EMAIL, "not-the-key")
    with pytest.raises(BridgeError) as err:
        bad.send_channel_message("1", "t", "x")
    assert "not-the-key" not in str(err.value)
    assert httpx.get(f"{URL}/api/v1/server_settings").json()["zulip_version"]


def test_bio_goes_to_a_custom_profile_field(bridge, monkeypatch):
    fields = bridge._call("GET", "/realm/profile_fields")["custom_fields"]
    bio = next((f for f in fields if f["name"] == "Agora bio"), None)
    fid = bio["id"] if bio else bridge._call("POST", "/realm/profile_fields", data={"name": "Agora bio", "field_type": 2})["id"]
    monkeypatch.setenv("AGORA_ZULIP_FIELD_IDS", f"bio={fid}")
    uid = _person(bridge, "Fay")
    bridge.update_profile(uid, {"bio": "Studies tide pools"})
    got = bridge._call("GET", f"/users/{uid}", params={"include_custom_profile_fields": "true"})["user"]
    assert got["profile_data"][str(fid)]["value"] == "Studies tide pools"
