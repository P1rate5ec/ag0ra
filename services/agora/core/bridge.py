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
    mutes: dict[str, set[str]] = field(default_factory=dict)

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
        mine = self.mutes.setdefault(zulip_user_id, set())
        (mine.add if muted else mine.discard)(muted_zulip_user_id)

    # Optional reconciliation reads (not in the ChatBridge protocol; callers use getattr and skip when missing).
    def list_channel_members(self, channel_id):
        return list(self.channels.get(channel_id, {}).get("members", []))

    def list_muted(self, zulip_user_id):
        return sorted(self.mutes.get(zulip_user_id, set()))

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

    # ---- conversation overview (optional; `agora.modules.chat` uses getattr). Mirrors ZulipBridge.recent_conversations:
    # members in `member_scoped` read with their own key (read flags from `read_by`), others through the bot (read None).
    member_scoped: set[str] = field(default_factory=set)
    read_by: dict[str, set[str]] = field(default_factory=dict)
    conversations_unreachable: bool = False

    def dm_members(self, conversation_id):
        ch = self.channels.get(conversation_id)
        return list(ch["members"]) if ch and ch.get("kind") == "dm" else None

    def recent_conversations(self, zulip_user_id, channel_ids, per_conversation=50, dm_window=300):
        self._rec("recent_conversations", zulip_user_id, list(channel_ids))
        if self.conversations_unreachable:
            raise RuntimeError("chat engine unreachable")
        scoped, seen = zulip_user_id in self.member_scoped, self.read_by.get(zulip_user_id, set())
        def msgs(cid):
            return [{**m, "read": (m["id"] in seen) if scoped else None} for m in self.messages.get(cid, [])[-per_conversation:]]
        out = [{"conversation_id": c, "kind": "channel", "name": self.channels[c].get("name", c), "messages": msgs(c)}
               if c in self.channels else {"conversation_id": c, "kind": "channel", "messages": [], "error": "unavailable"}
               for c in dict.fromkeys(channel_ids)]
        out += [{"conversation_id": c, "kind": "dm", "member_ids": list(ch["members"]), "messages": msgs(c)}
                for c, ch in self.channels.items() if ch.get("kind") == "dm" and zulip_user_id in ch["members"]]
        return {"scope": "member" if scoped else "bridge", "conversations": out}

    # ---- realm safety settings (optional; `agora.modules.bridge.realm_policy` uses getattr). The fake starts like a
    # fresh engine: every member may start DMs, invite people and create channels (i.e. OPEN until bootstrapped).
    realm_groups: list[dict[str, Any]] = field(default_factory=lambda: [
        {"id": i, "name": n, "members": [], "direct_subgroup_ids": []} for i, n in enumerate(
            ("role:internet", "role:owners", "role:administrators", "role:moderators", "role:fullmembers",
             "role:members", "role:everyone", "role:nobody"), start=1)])
    realm: dict[str, Any] = field(default_factory=lambda: {
        "direct_message_initiator_group": 6, "direct_message_permission_group": 7, "invite_required": False,
        "can_invite_users_group": 6, "create_multiuse_invite_group": 3, "enable_spectator_access": False,
        "can_create_web_public_channel_group": 2, "can_create_public_channel_group": 6,
        "can_create_private_channel_group": 6, "can_add_subscribers_group": 6})
    realm_bot_id: int = 900  # the bridge bot (a realm administrator, as the real setup requires)
    realm_unreachable: bool = False

    def realm_state(self, keys):
        self._rec("realm_state", list(keys))
        if self.realm_unreachable:
            raise RuntimeError("chat engine unreachable")
        groups = [dict(g) for g in self.realm_groups]
        for g in groups:
            if g["name"] == "role:administrators" and self.realm_bot_id not in g["members"]:
                g["members"] = [*g["members"], self.realm_bot_id]
        return {"settings": {k: self.realm.get(k) for k in keys}, "groups": groups, "bot_user_id": self.realm_bot_id}

    def update_realm(self, changes):
        self._rec("update_realm", dict(changes))
        if self.realm_unreachable:
            raise RuntimeError("chat engine unreachable")
        for k, v in changes.items():
            self.realm[k] = v["new"] if isinstance(v, dict) and "new" in v else v


@dataclass
class FakeSocialBridge:
    calls: list[tuple[str, tuple, dict]] = field(default_factory=list)
    statuses: list[dict[str, Any]] = field(default_factory=list)
    follows: dict[str, set[str]] = field(default_factory=dict)
    # Consent codes the fake engine accepts: code -> {"email", optional "account_id", "username"}.
    link_identities: dict[str, dict[str, Any]] = field(default_factory=dict)
    blocks: dict[str, set[str]] = field(default_factory=dict)
    notification_policies: dict[str, dict[str, str]] = field(default_factory=dict)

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
        self.blocks.setdefault(account_id, set()).add(target_account_id)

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
        self.blocks.setdefault(account_id, set()).discard(target_account_id)

    # Optional reconciliation read (not in the SocialBridge protocol; callers use getattr and skip when missing).
    def list_blocks(self, account_id):
        return sorted(self.blocks.get(account_id, set()))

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

    # ---- Home interactions (optional methods; the feed module uses getattr). Like the engine: a member acts with
    # their own account and only on statuses they can see; counts follow each toggle.
    favs: dict[str, set[str]] = field(default_factory=dict)  # status_id -> account ids
    reblogged_by: dict[str, set[str]] = field(default_factory=dict)
    bookmarked: dict[str, list[str]] = field(default_factory=dict)  # account_id -> status ids, newest last
    media: dict[str, dict[str, Any]] = field(default_factory=dict)

    def _visible(self, s: dict[str, Any], account_id: str) -> bool:
        vis = s.get("visibility", "public")
        if vis in ("public", "unlisted") or s["account_id"] == account_id:
            return True
        if account_id in (s.get("mentions") or []):  # people mentioned always see it (direct, or a reply to them)
            return True
        return vis == "private" and s["account_id"] in self.follows.get(account_id, set())

    def _as(self, s: dict[str, Any], account_id: str) -> dict[str, Any]:
        sid = s["id"]
        return {**s, "favourites": len(self.favs.get(sid, ())), "reblogs": len(self.reblogged_by.get(sid, ())),
                "replies": sum(1 for x in self.statuses if x.get("in_reply_to") == sid),
                "in_reply_to_id": s.get("in_reply_to"), "favourited": account_id in self.favs.get(sid, ()),
                "reblogged": account_id in self.reblogged_by.get(sid, ()),
                "bookmarked": sid in self.bookmarked.get(account_id, []),
                "media": [{k: v for k, v in self.media[m].items() if k not in ("owner", "data")}
                          for m in s.get("media_ids", []) if m in self.media]}

    def status_as(self, account_id, status_id):
        s = self.get_status(status_id)
        return self._as(s, account_id) if s and self._visible(s, account_id) else None

    def statuses_as(self, account_id, status_ids):
        return [x for x in (self.status_as(account_id, i) for i in status_ids) if x]

    def context(self, account_id, status_id):
        s, anc = self.get_status(status_id), []
        while s and s.get("in_reply_to"):
            s = self.get_status(s["in_reply_to"])
            if s and self._visible(s, account_id):
                anc.insert(0, self._as(s, account_id))
        desc, todo = [], [status_id]
        while todo:
            pid = todo.pop(0)
            for x in self.statuses:
                if x.get("in_reply_to") == pid and self._visible(x, account_id):
                    desc.append(self._as(x, account_id))
                    todo.append(x["id"])
        return {"ancestors": anc, "descendants": desc}

    def _toggle(self, name, account_id, status_id, on, store):
        self._rec(name, account_id, status_id, on=on)
        if self.status_as(account_id, status_id) is None:
            raise ValueError("status not found")
        (store.setdefault(status_id, set()).add if on else store.setdefault(status_id, set()).discard)(account_id)
        return self.status_as(account_id, status_id)

    def favourite(self, account_id, status_id, on=True):
        return self._toggle("favourite", account_id, status_id, on, self.favs)

    def reblog(self, account_id, status_id, on=True, visibility="public"):
        s = self.get_status(status_id)
        if on and s and s.get("visibility") not in ("public", "unlisted"):
            raise ValueError("this post cannot be reposted")
        return self._toggle("reblog", account_id, status_id, on, self.reblogged_by)

    def bookmark(self, account_id, status_id, on=True):
        self._rec("bookmark", account_id, status_id, on=on)
        if self.status_as(account_id, status_id) is None:
            raise ValueError("status not found")
        mine = [x for x in self.bookmarked.get(account_id, []) if x != status_id]
        self.bookmarked[account_id] = [*mine, status_id] if on else mine
        return self.status_as(account_id, status_id)

    def bookmarks(self, account_id, limit=40, max_id=None):
        return self.statuses_as(account_id, list(reversed(self.bookmarked.get(account_id, []))))[:limit]

    def upload_media(self, account_id, data, filename, mime, description):
        self._rec("upload_media", account_id, filename, mime, description, size=len(data))
        mid = new_id("md")
        self.media[mid] = {"id": mid, "type": "image", "url": f"https://social.local/media/{mid}",
                           "preview_url": f"https://social.local/media/{mid}/small", "description": description,
                           "owner": account_id, "data": data}
        return {k: v for k, v in self.media[mid].items() if k not in ("owner", "data")} | {"processing": False}

    def post_rich(self, account_id, text, visibility="public", in_reply_to=None, media_ids=None, spoiler_text="",
                  sensitive=False):
        for m in media_ids or []:
            if self.media.get(m, {}).get("owner") != account_id:
                raise ValueError("unknown media")
        sid = self.post_status(account_id, text, visibility, in_reply_to)
        s = self.get_status(sid)
        parent = self.get_status(in_reply_to) if in_reply_to else None
        s.update(media_ids=list(media_ids or []), spoiler_text=spoiler_text, sensitive=bool(sensitive or spoiler_text),
                 mentions=[parent["account_id"]] if parent else [])
        return sid

    def set_notification_policy(self, account_id, policy):
        """Optional (getattr): the member's feed notification policy (Mastodon 4.3+ /api/v2/notifications/policy)."""
        self._rec("set_notification_policy", account_id, dict(policy))
        self.notification_policies[account_id] = {**self.notification_policies.get(account_id, {}), **policy}
        return dict(self.notification_policies[account_id])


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
