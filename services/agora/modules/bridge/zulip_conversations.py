"""Read-only conversation overview for the Chats screen (`agora.modules.chat`): recent messages per conversation of ONE
member, so Agora can show previews, unread counts and exact deep links without rebuilding the chat engine.

Scope, in order of preference:
- "member": the member's own engine key is known (`user_keys`, filled by deployments that keep per-member keys).
  Reads run as the member, so the engine's own read flags give the unread state.
- "bridge": otherwise the bridge bot reads, scoped to the member: only the channel ids the CALLER passes (Agora checks
  the member is in those groups) and DMs that include the member (`dm-including`). Every DM includes the bridge bot
  (realm policy: only administrators start DMs, Agora opens them through the bot), so the bot sees exactly the
  member's DMs. Read flags are then the bot's, so they are dropped (`read: None`); Agora keeps its own read markers.

Nothing here stores message text. Mixed into `ZulipBridge` (kept separate so zulip_client.py stays small).
UNVERIFIED against a live engine: the `dm-including` narrow as the bot (documented since Zulip 7.0), and that
`flags` carries "read" for member-scoped reads.
"""
from __future__ import annotations

import json
import logging
from typing import Any

from .http import BridgeError

log = logging.getLogger("agora.bridge.zulip")


class ConversationReads:
    """Needs `_call`, `_make_client`, `_stream_name`, `_my_id` and `_parse_dm` from `ZulipBridge`."""

    def _member_client(self, zulip_user_id: str) -> Any:
        key = getattr(self, "user_keys", {}).get(str(zulip_user_id))
        return self._make_client(key) if key else None  # type: ignore[attr-defined]

    @staticmethod
    def _norm(m: dict[str, Any], member_scope: bool) -> dict[str, Any]:
        flags = m.get("flags")
        return {"id": str(m["id"]), "sender_id": str(m.get("sender_id", "")), "sender_name": m.get("sender_full_name", ""),
                "content": m.get("content", ""), "timestamp": m.get("timestamp"), "topic": m.get("subject") or None,
                "read": ("read" in flags) if member_scope and isinstance(flags, list) else None}

    def _fetch(self, client: Any, narrow: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
        body = self._call("GET", "/messages", client=client, params={  # type: ignore[attr-defined]
            "anchor": "newest", "num_before": max(1, min(limit, 1000)), "num_after": 0, "apply_markdown": "false",
            "client_gravatar": "true", "narrow": json.dumps(narrow)})
        return list(body.get("messages", []))

    def dm_members(self, conversation_id: str) -> list[str] | None:
        """Engine user ids in a DM conversation id (`dm:<sorted ids>`), or None for anything that is not a DM."""
        if not str(conversation_id).startswith("dm:"):
            return None
        try:
            return [str(i) for i in self._parse_dm(conversation_id)]  # type: ignore[attr-defined]
        except ValueError:
            return None

    def recent_conversations(self, zulip_user_id: str, channel_ids: list[str], per_conversation: int = 50,
                             dm_window: int = 300) -> dict[str, Any]:
        """{"scope": "member"|"bridge", "conversations": [{conversation_id, kind: channel|dm, name?, member_ids?,
        messages: [... newest last, each with "read": bool|None], error?}]}. A channel the engine refuses is returned
        with `error: "unavailable"` instead of failing the whole call; an unreachable engine raises."""
        client = self._member_client(zulip_user_id)
        member_scope = client is not None
        out: list[dict[str, Any]] = []
        for cid in dict.fromkeys(str(c) for c in channel_ids if c):
            try:
                name = self._stream_name(cid)  # type: ignore[attr-defined]
                raw = self._fetch(client, [{"operator": "stream", "operand": name}], per_conversation)
            except BridgeError as exc:
                if not exc.status or exc.status >= 500:  # the engine itself is failing: let the caller say so
                    raise
                log.info("conversation overview: a channel is unavailable (%s)", exc.status)
                out.append({"conversation_id": cid, "kind": "channel", "messages": [], "error": "unavailable"})
                continue
            out.append({"conversation_id": cid, "kind": "channel", "name": name,
                        "messages": [self._norm(m, member_scope) for m in raw]})
        narrow = [{"operator": "is", "operand": "dm"}, {"operator": "dm-including", "operand": int(zulip_user_id)}]
        dms: dict[str, dict[str, Any]] = {}
        for m in self._fetch(client, narrow, dm_window):
            ids = sorted(int(r["id"]) for r in (m.get("display_recipient") or []) if isinstance(r, dict) and "id" in r)
            if int(zulip_user_id) not in ids:  # defence in depth: never hand over a DM the member is not in
                continue
            cid = "dm:" + ",".join(str(i) for i in ids)
            conv = dms.setdefault(cid, {"conversation_id": cid, "kind": "dm", "member_ids": [str(i) for i in ids],
                                        "messages": []})
            conv["messages"].append(self._norm(m, member_scope))
        for conv in dms.values():
            conv["messages"] = conv["messages"][-per_conversation:]
        out.extend(dms.values())
        return {"scope": "member" if member_scope else "bridge", "conversations": out}
