"""How a chat message addresses a bot. The chat engine writes mentions as `@**Bot Name**` (or `@**Bot Name|12**`,
`@_**Bot Name**` when silent) in markdown, and as `@Bot Name` once rendered HTML is turned into text; people also
type `@handle`. The engine may add a short ` [tag]` to a bot's name when the name was already taken there."""
from __future__ import annotations

import re
from collections.abc import Sequence

from .models import Bot

_MD = re.compile(r"^@_?\*\*([^*|]+?)(?:\|(\d+))?\*\*(?:\s+(.*))?$", re.IGNORECASE | re.DOTALL)
_HANDLE = re.compile(r"^@([a-z0-9_-]{2,40})(?:\s+(.*))?$", re.IGNORECASE | re.DOTALL)
_TAG = r"(?:\s*\[[^\]\s]{1,12}\])?"


def _norm(name: str) -> str:
    return re.sub(_TAG + "$", "", name.strip()).strip().lower()


def addressed_bot(text: str, bots: Sequence[Bot]) -> tuple[Bot, str] | None:
    """(bot, the rest of the message) if `text` starts with a mention of one of `bots`, else None."""
    text = (text or "").strip()
    if not text.startswith("@"):
        return None
    if (m := _MD.match(text)):
        name, zid, rest = _norm(m.group(1)), m.group(2), (m.group(3) or "").strip()
        for b in bots:
            if (zid and b.zulip_bot_user_id and str(b.zulip_bot_user_id) == zid) or name in (b.name.lower(), b.handle):
                return b, rest
        return None
    for b in sorted(bots, key=lambda x: len(x.name), reverse=True):  # rendered "@Bot Name rest"
        m = re.match(r"^@" + re.escape(b.name) + _TAG + r"(?=$|[\s:,])[:,]?\s*(.*)$", text, re.IGNORECASE | re.DOTALL)
        if m:
            return b, m.group(1).strip()
    if (m := _HANDLE.match(text)):
        handle = m.group(1).lower()
        for b in bots:
            if b.handle == handle:
                return b, (m.group(2) or "").strip()
    return None
