"""Chat call provider and link previews are pinned by the realm policy (third-pass audit N7, N21).

Before the fix the policy did not look at the call settings at all, so a fresh chat engine kept its default call
provider (the public meet.jit.si) and an organization admin could switch to any outside provider unnoticed."""
from __future__ import annotations

import urllib.parse

import httpx

from agora.core.bridge import FakeChatBridge
from agora.core.meetings import web_url
from agora.modules.bridge import realm_policy as rp
from agora.modules.bridge.zulip_client import ZulipBridge

CALLS = ("video_chat_provider", "jitsi_server_url", "inline_url_embed_preview")


def _fresh() -> FakeChatBridge:
    """A fresh engine: Jitsi provider on the engine's default (public) server, previews as the engine left them."""
    chat = FakeChatBridge()
    chat.realm.update({"video_chat_provider": 1, "jitsi_server_url": None})
    return chat


def test_fresh_engine_call_settings_are_open():
    res = rp.check(_fresh())
    assert res.status == "open" and "jitsi_server_url" in res.problems


def test_outside_provider_or_public_jitsi_is_open():
    chat = _fresh()
    chat.realm.update({"jitsi_server_url": "https://meet.jit.si", "inline_url_embed_preview": True})
    res = rp.check(chat)
    assert {"jitsi_server_url", "inline_url_embed_preview"} <= set(res.problems)
    chat.realm.update({"video_chat_provider": 3, "jitsi_server_url": f"{web_url()}/meet/chat"})  # Zoom
    assert "video_chat_provider" in rp.check(chat).problems


def test_ensure_pins_agora_meet_link_and_is_idempotent():
    chat = _fresh()
    chat.realm.update({"video_chat_provider": 4})  # BigBlueButton
    res = rp.ensure(chat)
    assert res.status == "ok" and set(CALLS) <= set(res.applied)
    sent = chat.called("update_realm")[0][0][0]
    assert sent["video_chat_provider"] == 1 and sent["inline_url_embed_preview"] is False
    # Zulip takes jitsi_server_url as a JSON-encoded string (Json[str]).
    assert sent["jitsi_server_url"] == f'"{web_url()}/meet/chat"'
    again = rp.ensure(chat)
    assert again.status == "ok" and again.applied == []


def test_agora_link_already_set_is_ok():
    chat = FakeChatBridge()
    rp.ensure(chat)
    chat.realm.update({"jitsi_server_url": f"{web_url()}/meet/chat"})  # as the real engine reports it (unquoted)
    assert not {"jitsi_server_url", "video_chat_provider"} & set(rp.check(chat).problems)


def test_zulip_client_sends_json_quoted_url():
    sent: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "PATCH":
            sent.append(req.content.decode())
        return httpx.Response(200, json={"result": "success"})

    z = ZulipBridge("https://chat.example", "bot@z", "k", transport=httpx.MockTransport(handler),
                    admin_auth=("owner@z", "ok"))
    z.update_realm({"jitsi_server_url": f'"{web_url()}/meet/chat"', "video_chat_provider": 1})
    form = urllib.parse.parse_qs(sent[0])
    assert form["jitsi_server_url"] == [f'"{web_url()}/meet/chat"'] and form["video_chat_provider"] == ["1"]
