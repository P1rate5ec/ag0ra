"""The bundled data export: every module's data, the member's chat messages and feed posts where the bridges can
provide them, and a manifest of what is included and what has to be exported elsewhere. JSON or a zip.

Optional bridge methods (getattr; absence is noted in the manifest, never an error):
- chat: `export_user_messages(zulip_user_id, limit=10000) -> list[dict]` (messages the member sent)
- feed: `account_statuses(account_id, limit=10000) -> list[dict]` (the member's own posts)
"""
from __future__ import annotations

import io
import json
import zipfile
from typing import Any

from sqlalchemy.orm import Session

from agora.core.bridge import get_chat_bridge, get_social_bridge
from agora.core.models import User

from . import service

FORMAT = "agora-export/2"
LIMIT = 10000
ELSEWHERE = [
    {"what": "Sign-in details (password, linked sign-in providers, two-step codes)",
     "how": "Open Settings > Security > Manage sign-in. Agora never sees your password."},
    {"what": "Feed followers, follows, lists and uploaded media",
     "how": "Use the feed's own export in its settings (Import and export)."},
    {"what": "Video calls", "how": "Agora does not record calls, so there is nothing to export."},
    {"what": "Messages other people sent you in chat",
     "how": "They belong to the conversation; read them in chat, or ask support for a conversation export."},
]


def _bridge_items(bridge: Any, method: str, ident: str | None) -> tuple[list[dict] | None, str]:
    """(items, why_missing)."""
    if not ident:
        return None, "no linked account"
    fn = getattr(bridge, method, None)
    if fn is None:
        return None, "not available from this server yet"
    try:
        items = fn(ident, limit=LIMIT)
    except Exception as exc:  # noqa: BLE001
        return None, f"could not be fetched ({type(exc).__name__}); try again later"
    return [dict(i) for i in (items or [])], ""


def build(db: Session, user_id: str) -> dict[str, Any]:
    base = service.collect_export(db, user_id)
    user = db.get(User, user_id)
    chat, chat_why = _bridge_items(get_chat_bridge(), "export_user_messages", user.zulip_user_id if user else None)
    feed, feed_why = _bridge_items(get_social_bridge(), "account_statuses", user.mastodon_account_id if user else None)
    included = [{"section": f"modules.{name}", "what": f"Your data in {name.replace('_', ' ')}"}
                for name in sorted(base["modules"])]
    missing: list[dict[str, str]] = [{"section": f"modules.{n}", "what": f"Your data in {n}", "why": e}
                                     for n, e in sorted(base["errors"].items())]
    for key, items, why, what in (("chat_messages", chat, chat_why, "Chat messages you sent"),
                                  ("feed_posts", feed, feed_why, "Your feed posts")):
        if items is None:
            missing.append({"section": key, "what": what, "why": why})
        else:
            included.append({"section": key, "what": what, "count": str(len(items))})
    base["chat_messages"] = chat
    base["feed_posts"] = feed
    base["manifest"] = {"format": FORMAT, "complete": base["complete"], "included": included, "not_included": missing,
                        "export_elsewhere": ELSEWHERE}
    return base


README = """Your Agora data
================

manifest.json      what this export holds, what is missing and why, and what to export elsewhere
account.json       everything in one file (the same data as the folders below)
modules/*.json     your data in each part of Agora
chat/messages.json chat messages you sent (when available)
feed/posts.json    your feed posts (when available)

Dates are in UTC (ISO 8601). Keep this file safe: it holds your private data.
"""


def to_zip(bundle: dict[str, Any]) -> bytes:
    def dump(obj: Any) -> str:
        return json.dumps(obj, indent=2, default=str, ensure_ascii=False)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("README.txt", README)
        z.writestr("manifest.json", dump(bundle["manifest"]))
        z.writestr("account.json", dump(bundle))
        for name, data in bundle["modules"].items():
            z.writestr(f"modules/{name}.json", dump(data))
        if bundle.get("chat_messages") is not None:
            z.writestr("chat/messages.json", dump(bundle["chat_messages"]))
        if bundle.get("feed_posts") is not None:
            z.writestr("feed/posts.json", dump(bundle["feed_posts"]))
    return buf.getvalue()
