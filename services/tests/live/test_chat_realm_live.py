"""Chat realm safety settings (audit C3) against a real chat engine. Skipped unless AGORA_LIVE_ZULIP_URL,
AGORA_LIVE_ZULIP_BOT_EMAIL/KEY and AGORA_LIVE_ZULIP_ADMIN_EMAIL/KEY are set (scripts/live_local.sh). The admin must be
an organization OWNER (invite_required). CHANGES THE REALM'S SETTINGS: run only on a test engine.
Needs the engine's password login (EmailAuthBackend) for the two throwaway members."""
from __future__ import annotations

import os
import secrets

import httpx
import pytest

from agora.modules.bridge import realm_policy as rp
from agora.modules.bridge.http import BridgeError
from agora.modules.bridge.zulip_client import ZulipBridge

URL = os.environ.get("AGORA_LIVE_ZULIP_URL", "")
BOT = (os.environ.get("AGORA_LIVE_ZULIP_BOT_EMAIL", ""), os.environ.get("AGORA_LIVE_ZULIP_BOT_KEY", ""))
ADMIN = (os.environ.get("AGORA_LIVE_ZULIP_ADMIN_EMAIL", ""), os.environ.get("AGORA_LIVE_ZULIP_ADMIN_KEY", ""))
pytestmark = pytest.mark.skipif(not (URL and all(BOT) and all(ADMIN)), reason="needs a live chat engine (live_local.sh)")


def _member(bridge: ZulipBridge) -> tuple[str, ZulipBridge]:
    """A throwaway member with a known password, and a client acting as that member."""
    tag, pw = secrets.token_hex(3), secrets.token_urlsafe(16)
    email = f"realm-{tag}@agora-test.example"
    uid = str(bridge._call("POST", "/users", data={"email": email, "full_name": f"Realm {tag}", "password": pw})["user_id"])
    key = httpx.post(f"{URL.rstrip('/')}/api/v1/fetch_api_key", data={"username": email, "password": pw}).json()["api_key"]
    return uid, ZulipBridge(URL, email, key)


def test_realm_safety_settings_live():
    bridge = ZulipBridge(URL, *BOT, admin_auth=ADMIN)
    res = rp.ensure(bridge)
    assert res.status == "ok", res.as_dict()
    assert rp.ensure(bridge).applied == []  # idempotent
    alice, as_alice = _member(bridge)
    bob, _ = _member(bridge)
    with pytest.raises(BridgeError):  # a member cannot start a DM with a stranger
        as_alice._call("POST", "/messages", data={"type": "direct", "to": [int(bob)], "content": "hi"})
    conv = bridge.open_dm([alice, bob], "Agora intro")  # the bridge bot (an administrator) can
    as_alice._call("POST", "/messages", data={"type": "direct", "to": bridge._parse_dm(conv), "content": "hello"})
    with pytest.raises(BridgeError):  # nor create a channel and pull someone in
        as_alice._call("POST", "/users/me/subscriptions", data={
            "subscriptions": [{"name": f"side-{secrets.token_hex(3)}"}], "principals": [int(bob)]})
