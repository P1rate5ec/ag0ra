"""The Bridge: the only code that writes into Zulip (chat) and Mastodon (feed).

Modules depend on these two protocols and get an implementation from `get_chat_bridge()` /
`get_social_bridge()`. With no server configured the in-memory fakes are used, which is what tests
and local dev run on. The real HTTP implementations live in `agora.modules.bridge`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from .config import get_settings
from .ids import new_id


class ChatBridge(Protocol):
    def create_user(self, email: str, full_name: str) -> str: ...
    def update_profile(self, zulip_user_id: str, fields: dict[str, Any]) -> None: ...
    def deactivate_user(self, zulip_user_id: str) -> None: ...
    def create_bot(self, owner_zulip_user_id: str | None, name: str, short_name: str) -> dict[str, str]:
        """Returns {"user_id", "email", "api_key"}."""
        ...
    def open_dm(self, zulip_user_ids: list[str], first_message: str) -> str:
        """Open a group DM between the users, posted by the Agora bridge bot. Returns a conversation id."""
        ...
    def create_private_channel(self, name: str, member_zulip_user_ids: list[str], description: str = "") -> str: ...
    def add_channel_members(self, channel_id: str, zulip_user_ids: list[str]) -> None: ...
    def remove_channel_members(self, channel_id: str, zulip_user_ids: list[str]) -> None: ...
    def send_channel_message(self, channel_id: str, topic: str, content: str, as_bot: str | None = None) -> str: ...
    def send_dm(self, conversation_id: str, content: str, as_bot: str | None = None) -> str: ...
    def get_messages(self, channel_id: str, topic: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        """Newest last. Each: {"id", "sender_id", "sender_name", "content", "timestamp", "topic"}."""
        ...
    def set_muted(self, zulip_user_id: str, muted_zulip_user_id: str, muted: bool) -> None: ...
    # Added in wave 2 (integration). Callers should still tolerate bridges without them (`getattr`).
    def reactivate_user(self, zulip_user_id: str) -> None: ...
    def delete_message(self, message_id: str) -> None: ...
    def send_as_user(self, zulip_user_id: str, conversation_id: str, content: str, topic: str | None = None) -> str:
        """Post as a specific human. `conversation_id` is a DM id or a channel id (then `topic` is used).
        Real Zulip needs that user's own API key; without it the bridge bot posts with the author named."""
        ...
    # Optional (search module). Callers use getattr and treat a missing method as "not available".
    def search_messages(self, zulip_user_id: str, query: str, limit: int = 20) -> list[dict[str, Any]]:
        """Messages THIS user can see that match `query`, newest first. Each: get_messages keys plus
        "conversation_id" (channel id or DM id). Must never search as anyone else; [] when not possible."""
        ...


class SocialBridge(Protocol):
    def create_account(self, username: str, email: str, display_name: str) -> str:
        """Deprecated, not the provisioning path (LIVE-002: the real stack closes API sign-up). Feed accounts are
        made by the engine at the member's first single sign-on; Agora links them with authorize_url/link_account."""
        ...
    def authorize_url(self, state: str, code_challenge: str, redirect_uri: str) -> str:
        """The engine's OAuth consent URL for Agora's app (PKCE S256), opened in the member's browser."""
        ...
    def link_account(self, code: str, code_verifier: str, redirect_uri: str, expected_email: str | None = None) -> dict[str, Any]:
        """Exchange the consent code for the member's token and check it (verify_credentials). The token is kept
        only if the engine account's e-mail (admin API) equals `expected_email`; otherwise it is revoked.
        Returns {"account_id", "username", "email", "email_matches"}."""
        ...
    def update_profile(self, account_id: str, fields: dict[str, Any]) -> None: ...
    def suspend_account(self, account_id: str) -> None: ...
    def delete_account(self, account_id: str) -> None: ...
    def post_status(self, account_id: str, text: str, visibility: str = "public", in_reply_to: str | None = None) -> str: ...
    def follow(self, account_id: str, target_account_id: str) -> None: ...
    def unfollow(self, account_id: str, target_account_id: str) -> None: ...
    def block(self, account_id: str, target_account_id: str) -> None: ...
    def following(self, account_id: str) -> list[str]: ...
    def home_timeline(self, account_id: str, limit: int = 40, max_id: str | None = None) -> list[dict[str, Any]]:
        """Each status: {"id", "account_id", "text", "created_at", "replies", "reblogs", "favourites", "url"}."""
        ...
    def public_timeline(self, limit: int = 40, max_id: str | None = None) -> list[dict[str, Any]]: ...
    def get_status(self, status_id: str) -> dict[str, Any] | None: ...
    # Added in wave 2 (integration).
    def unsuspend_account(self, account_id: str) -> None: ...
    def unblock(self, account_id: str, target_account_id: str) -> None: ...
    def delete_status(self, status_id: str, account_id: str | None = None) -> None:
        """Remove a status (moderation). With `account_id` the author's token is used, else the admin API."""
        ...
    # Optional (search module). Callers use getattr.
    def search_statuses(self, query: str, limit: int = 20, account_id: str | None = None) -> list[dict[str, Any]]:
        """Statuses matching `query` (as `account_id` when its token is known). Each: home_timeline keys plus
        "visibility". Callers still keep only public statuses or the viewer's own."""
        ...


@dataclass
class FakeChatBridge:
    calls: list[tuple[str, tuple, dict]] = field(default_factory=list)
    messages: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    channels: dict[str, dict[str, Any]] = field(default_factory=dict)

    def _rec(self, name: str, *a: Any, **k: Any) -> None:
        self.calls.append((name, a, k))

    def called(self, name: str) -> list[tuple[tuple, dict]]:
        return [(a, k) for n, a, k in self.calls if n == name]

    def create_user(self, email, full_name):
        self._rec("create_user", email, full_name)
        return new_id("z")

    def update_profile(self, zulip_user_id, fields):
        self._rec("update_profile", zulip_user_id, fields)

    def deactivate_user(self, zulip_user_id):
        self._rec("deactivate_user", zulip_user_id)

    def create_bot(self, owner_zulip_user_id, name, short_name):
        self._rec("create_bot", owner_zulip_user_id, name, short_name)
        return {"user_id": new_id("zbot"), "email": f"{short_name}-bot@agora.local", "api_key": new_id("key")}

    def open_dm(self, zulip_user_ids, first_message):
        self._rec("open_dm", zulip_user_ids, first_message)
        cid = new_id("dm")
        self.channels[cid] = {"kind": "dm", "members": list(zulip_user_ids)}
        self._append(cid, None, first_message, "bridge-bot")
        return cid

    def create_private_channel(self, name, member_zulip_user_ids, description=""):
        self._rec("create_private_channel", name, member_zulip_user_ids, description)
        cid = new_id("ch")
        self.channels[cid] = {"kind": "channel", "name": name, "members": list(member_zulip_user_ids), "description": description}
        return cid

    def add_channel_members(self, channel_id, zulip_user_ids):
        self._rec("add_channel_members", channel_id, zulip_user_ids)
        self.channels.setdefault(channel_id, {"members": []})["members"].extend(zulip_user_ids)

    def remove_channel_members(self, channel_id, zulip_user_ids):
        self._rec("remove_channel_members", channel_id, zulip_user_ids)
        ch = self.channels.setdefault(channel_id, {"members": []})
        ch["members"] = [m for m in ch["members"] if m not in zulip_user_ids]

    def _append(self, cid, topic, content, sender):
        mid = new_id("m")
        self.messages.setdefault(cid, []).append(
            {"id": mid, "sender_id": sender, "sender_name": sender, "content": content, "timestamp": len(self.calls), "topic": topic}
        )
        return mid

    def send_channel_message(self, channel_id, topic, content, as_bot=None):
        self._rec("send_channel_message", channel_id, topic, content, as_bot=as_bot)
        return self._append(channel_id, topic, content, as_bot or "bridge-bot")

    def send_dm(self, conversation_id, content, as_bot=None):
        self._rec("send_dm", conversation_id, content, as_bot=as_bot)
        return self._append(conversation_id, None, content, as_bot or "bridge-bot")

    def get_messages(self, channel_id, topic=None, limit=100):
        msgs = [m for m in self.messages.get(channel_id, []) if topic is None or m["topic"] == topic]
        return msgs[-limit:]

    def set_muted(self, zulip_user_id, muted_zulip_user_id, muted):
        self._rec("set_muted", zulip_user_id, muted_zulip_user_id, muted)

    def reactivate_user(self, zulip_user_id):
        self._rec("reactivate_user", zulip_user_id)

    def delete_message(self, message_id):
        self._rec("delete_message", message_id)
        for msgs in self.messages.values():
            msgs[:] = [m for m in msgs if m["id"] != message_id]

    def send_as_user(self, zulip_user_id, conversation_id, content, topic=None):
        self._rec("send_as_user", zulip_user_id, conversation_id, content, topic=topic)
        return self._append(conversation_id, topic, content, zulip_user_id)

    def search_messages(self, zulip_user_id, query, limit=20):
        """Only conversations the user is a member of (or wrote in); case-insensitive substring match."""
        q = (query or "").lower()
        out = []
        for cid, msgs in self.messages.items():
            members = self.channels.get(cid, {}).get("members", [])
            for m in msgs:
                if (zulip_user_id in members or m["sender_id"] == zulip_user_id) and q and q in (m["content"] or "").lower():
                    out.append({**m, "conversation_id": cid})
        out.sort(key=lambda m: m["timestamp"], reverse=True)
        return out[:limit]


@dataclass
class FakeSocialBridge:
    calls: list[tuple[str, tuple, dict]] = field(default_factory=list)
    statuses: list[dict[str, Any]] = field(default_factory=list)
    follows: dict[str, set[str]] = field(default_factory=dict)
    # Consent codes the fake engine accepts: code -> {"email", optional "account_id", "username"}.
    link_identities: dict[str, dict[str, Any]] = field(default_factory=dict)

    def _rec(self, name: str, *a: Any, **k: Any) -> None:
        self.calls.append((name, a, k))

    def called(self, name: str) -> list[tuple[tuple, dict]]:
        return [(a, k) for n, a, k in self.calls if n == name]

    def create_account(self, username, email, display_name):
        self._rec("create_account", username, email, display_name)
        return new_id("ma")

    def authorize_url(self, state, code_challenge, redirect_uri):
        self._rec("authorize_url", state, code_challenge, redirect_uri)
        from urllib.parse import urlencode

        q = urlencode({"client_id": "fake-agora", "response_type": "code", "redirect_uri": redirect_uri, "state": state,
                       "code_challenge": code_challenge, "code_challenge_method": "S256", "scope": "read write"})
        return f"https://social.local/oauth/authorize?{q}"

    def link_account(self, code, code_verifier, redirect_uri, expected_email=None):
        self._rec("link_account", code, code_verifier, redirect_uri, expected_email=expected_email)
        ident = self.link_identities.get(code)
        if ident is None:
            raise ValueError("invalid consent code")
        ident.setdefault("account_id", new_id("ma"))
        email = ident.get("email")
        matches = bool(email) and (expected_email is None or email.lower() == expected_email.lower())
        return {"account_id": ident["account_id"], "username": ident.get("username", "member"), "email": email,
                "email_matches": matches}

    def update_profile(self, account_id, fields):
        self._rec("update_profile", account_id, fields)

    def suspend_account(self, account_id):
        self._rec("suspend_account", account_id)

    def delete_account(self, account_id):
        self._rec("delete_account", account_id)

    def post_status(self, account_id, text, visibility="public", in_reply_to=None):
        self._rec("post_status", account_id, text, visibility=visibility, in_reply_to=in_reply_to)
        sid = new_id("st")
        self.statuses.append(
            {"id": sid, "account_id": account_id, "text": text, "created_at": f"2026-01-01T00:00:{len(self.statuses):02d}Z",
             "replies": 0, "reblogs": 0, "favourites": 0, "url": f"https://social.local/@{account_id}/{sid}",
             "visibility": visibility, "in_reply_to": in_reply_to}
        )
        return sid

    def follow(self, account_id, target_account_id):
        self._rec("follow", account_id, target_account_id)
        self.follows.setdefault(account_id, set()).add(target_account_id)

    def unfollow(self, account_id, target_account_id):
        self._rec("unfollow", account_id, target_account_id)
        self.follows.setdefault(account_id, set()).discard(target_account_id)

    def block(self, account_id, target_account_id):
        self._rec("block", account_id, target_account_id)
        self.follows.setdefault(account_id, set()).discard(target_account_id)

    def following(self, account_id):
        return sorted(self.follows.get(account_id, set()))

    def home_timeline(self, account_id, limit=40, max_id=None):
        mine = self.follows.get(account_id, set()) | {account_id}
        return [s for s in reversed(self.statuses) if s["account_id"] in mine][:limit]

    def public_timeline(self, limit=40, max_id=None):
        return [s for s in reversed(self.statuses) if s.get("visibility", "public") == "public"][:limit]

    def get_status(self, status_id):
        return next((s for s in self.statuses if s["id"] == status_id), None)

    def unsuspend_account(self, account_id):
        self._rec("unsuspend_account", account_id)

    def unblock(self, account_id, target_account_id):
        self._rec("unblock", account_id, target_account_id)

    def delete_status(self, status_id, account_id=None):
        self._rec("delete_status", status_id, account_id)
        self.statuses[:] = [s for s in self.statuses if s["id"] != status_id]

    def search_statuses(self, query, limit=20, account_id=None):
        q = (query or "").lower()
        hits = [s for s in reversed(self.statuses) if q and q in s["text"].lower()
                and (s.get("visibility", "public") == "public" or s["account_id"] == account_id)]
        return hits[:limit]

    # Optional safety calls (not in the SocialBridge protocol; callers use getattr).
    def mute(self, account_id, target_account_id):
        self._rec("mute", account_id, target_account_id)

    def unmute(self, account_id, target_account_id):
        self._rec("unmute", account_id, target_account_id)

    def set_filters(self, account_id, words):
        self._rec("set_filters", account_id, list(words))


_chat: ChatBridge | None = None
_social: SocialBridge | None = None


def get_chat_bridge() -> ChatBridge:
    global _chat
    if _chat is None:
        if get_settings().zulip_url:
            from agora.modules.bridge.zulip_client import ZulipBridge  # real implementation

            _chat = ZulipBridge.from_settings()
        else:
            _chat = FakeChatBridge()
    return _chat


def get_social_bridge() -> SocialBridge:
    global _social
    if _social is None:
        if get_settings().mastodon_url:
            from agora.modules.bridge.mastodon_client import MastodonBridge  # real implementation

            _social = MastodonBridge.from_settings()
        else:
            _social = FakeSocialBridge()
    return _social


def set_bridges(chat: ChatBridge | None = None, social: SocialBridge | None = None) -> None:
    """Override the bridges (tests, or app startup)."""
    global _chat, _social
    if chat is not None:
        _chat = chat
    if social is not None:
        _social = social


def post_status_and_publish(db: Any, user_id: str | None, account_id: str, text: str, visibility: str = "public",
                            in_reply_to: str | None = None) -> str:
    """Post a status as `account_id` and publish `feed.status` right away (same payload as the Mastodon webhook),
    so the feed index does not depend on the webhook arriving. Indexing is idempotent if the webhook also fires."""
    from . import events
    from .ids import utcnow

    sid = get_social_bridge().post_status(account_id, text, visibility, in_reply_to)
    events.publish(db, "feed.status", {
        "event": "status.created", "status_id": sid, "account_id": account_id, "user_id": user_id, "text": text,
        "url": None, "visibility": visibility, "in_reply_to_id": in_reply_to, "created_at": utcnow().isoformat()})
    return sid
