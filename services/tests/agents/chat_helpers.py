"""Seed the fake chat engine with messages from real members (sender id + real timestamp), as the engine reports them."""
from __future__ import annotations

import time
from typing import Any

from agora.core.ids import new_id


def post(chat: Any, channel_id: str, topic: str | None, user: Any, text: str, ts: float | None = None) -> str:
    mid = new_id("m")
    chat.messages.setdefault(channel_id, []).append(
        {"id": mid, "sender_id": user.zulip_user_id, "sender_name": user.display_name, "content": text,
         "timestamp": time.time() if ts is None else ts, "topic": topic})
    return mid
