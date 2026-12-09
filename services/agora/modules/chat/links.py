"""Exact deep links into the chat engine's web app (Zulip narrow URLs, `https://chat.<domain>/#narrow/...`).

Encoding follows the engine's own `encodeHashComponent` (encodeURIComponent, then "%" -> ".", "(" -> ".28",
")" -> ".29", "." -> ".2E"). Channel links use `channel/<id>-<slug>` (the id decides, the slug is cosmetic);
DM links list the OTHER participants' ids (`dm/<ids>-dm|group`), the form the engine itself generates.
"""
from __future__ import annotations

import os
import re
from urllib.parse import quote

_REPL = {"%": ".", "(": ".28", ")": ".29", ".": ".2E"}


def encode_hash_component(s: str) -> str:
    return re.sub(r"[%().]", lambda m: _REPL[m.group()], quote(s, safe="!~*'()"))


def channel_narrow(channel_id: str, name: str | None = None, topic: str | None = None, near: str | None = None) -> str:
    out = f"#narrow/channel/{encode_hash_component(str(channel_id))}"
    if name:
        out += "-" + encode_hash_component(name.replace(" ", "-"))
    if topic:
        out += "/topic/" + encode_hash_component(topic)
    if near:
        out += f"/near/{encode_hash_component(str(near))}"
    return out


def dm_narrow(member_ids: list[str], viewer_zulip_id: str | None, near: str | None = None) -> str:
    others = sorted({str(i) for i in member_ids} - {str(viewer_zulip_id or "")}, key=lambda x: (len(x), x))
    if not others:  # a note to self
        others = [str(viewer_zulip_id)]
    out = f"#narrow/dm/{','.join(encode_hash_component(i) for i in others)}-{'dm' if len(others) == 1 else 'group'}"
    if near:
        out += f"/near/{encode_hash_component(str(near))}"
    return out


def public_base() -> str:
    """`AGORA_CHAT_PUBLIC_URL`: the chat web app as members' browsers reach it (e.g. https://chat.example.org).
    Unset = links are returned as narrows only and the client prefixes its own chat URL."""
    return os.environ.get("AGORA_CHAT_PUBLIC_URL", "").strip().rstrip("/")


def absolute(narrow: str) -> str | None:
    base = public_base()
    return f"{base}/{narrow}" if base else None
