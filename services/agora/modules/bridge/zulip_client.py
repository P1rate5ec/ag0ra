"""Real ChatBridge: the Zulip REST API over httpx (basic auth: bot email + API key).

The bridge bot must be a realm administrator with can_create_users (it creates and deactivates users). Zulip refuses
bot credentials on /bots ("This endpoint does not accept bot requests"), so creating agent bots needs `admin_auth`: the
email + API key of a human realm administrator (a provisioning account). Endpoints are listed in README.md; they were
checked against Zulip 11.6 by services/tests/live/test_zulip_live.py.
"""
from __future__ import annotations

import json
import logging
import re
import secrets
import unicodedata
from typing import Any

import httpx

from agora.core.config import get_settings

from .http import BridgeError, error_detail
from .zulip_conversations import ConversationReads

log = logging.getLogger("agora.bridge.zulip")

CHANNEL_NAME_MAX = 60  # the engine's limit on channel names
CHANNEL_DESCRIPTION_MAX = 1024
_NON_SLUG = re.compile(r"[^a-z0-9]+")


def tombstone_email(zulip_user_id: str) -> str:
    """Address a deleted member's chat account moves to, so their real email is free again."""
    return f"deleted-{zulip_user_id}-{secrets.token_hex(4)}@users.agora.invalid"


def channel_name(group_name: str, suffix: str | None = None) -> str:
    """`<slug of the group name>-<8 hex>`, at most 60 characters: auto names ("Paper: <title>", "Interview: ...") fit,
    and two groups with the same name never share a channel (each gets its own random suffix)."""
    tail = "-" + (suffix or secrets.token_hex(4))
    slug = unicodedata.normalize("NFKD", group_name).encode("ascii", "ignore").decode().lower()
    slug = _NON_SLUG.sub("-", slug).strip("-")[: CHANNEL_NAME_MAX - len(tail)].rstrip("-") or "group"
    return slug + tail


class ZulipBridge(ConversationReads):
    def __init__(self, base_url: str, bot_email: str, api_key: str, transport: httpx.BaseTransport | None = None,
                 admin_auth: tuple[str, str] | None = None):
        self.base_url = base_url.rstrip("/")
        self._transport = transport
        self._auth = (bot_email, api_key)
        self._client = self._make_client(self._auth)
        # Human realm admin for the human-only endpoints (/bots); falls back to the bridge bot (refused by real Zulip).
        self._admin_client = self._make_client(admin_auth) if admin_auth and all(admin_auth) else self._client
        self.bot_email = bot_email
        self._me: str | None = None
        self._stream_names: dict[str, str] = {}
        self._user_ids: dict[str, int] = {}
        # bot user id / email -> api key, filled by create_bot or register_bot_key, so as_bot can post as that bot
        self.bot_keys: dict[str, tuple[str, str]] = {}

    @classmethod
    def from_settings(cls) -> ZulipBridge:
        s = get_settings()
        admin = (s.zulip_admin_email, s.zulip_admin_api_key)
        return cls(s.zulip_url, s.zulip_bot_email, s.zulip_bot_api_key, admin_auth=admin)

    def _make_client(self, auth: tuple[str, str]) -> httpx.Client:
        return httpx.Client(base_url=f"{self.base_url}/api/v1", auth=auth, transport=self._transport, timeout=15.0)

    def _call(self, method: str, path: str, *, data: dict | None = None, params: dict | None = None,
              client: httpx.Client | None = None, ok_codes: tuple[int, ...] = ()) -> dict[str, Any]:
        enc = {k: (json.dumps(v) if isinstance(v, (list, dict, bool)) else v) for k, v in (data or {}).items()}
        resp = (client or self._client).request(method, path, data=enc or None, params=params)
        if resp.status_code >= 400 and resp.status_code not in ok_codes:
            raise BridgeError(f"zulip {method} {path.split('?')[0]}", resp.status_code, error_detail(resp))
        body: dict[str, Any] = resp.json() if resp.content else {}
        if body.get("result") == "error" and resp.status_code not in ok_codes:
            raise BridgeError(f"zulip {method} {path}", resp.status_code, str(body.get("msg", ""))[:200])
        return body

    def _my_id(self) -> str:
        if self._me is None:
            self._me = str(self._call("GET", "/users/me")["user_id"])
        return self._me

    # ---- users
    def create_user(self, email: str, full_name: str) -> str:
        # Users sign in through Keycloak OIDC, so the password is random and never shown to anyone.
        resp = self._post_user(email, full_name)
        if resp.get("result") == "success":
            return str(resp["user_id"])
        # Retry-safe: the user may exist already (a previous attempt succeeded but we lost the reply).
        found = self._call("GET", f"/users/{email}", ok_codes=(400, 404))
        if found.get("result") == "success":
            user = found.get("user") or {}
            if user.get("is_active", True):
                return str(user["user_id"])
            return self._replace_deactivated(email, full_name, str(user["user_id"]))
        raise BridgeError("zulip create_user", 400, str(resp.get("msg", ""))[:200])

    def _post_user(self, email: str, full_name: str) -> dict[str, Any]:
        return self._call("POST", "/users", data={"email": email, "full_name": full_name,
                                                  "password": secrets.token_urlsafe(32)}, ok_codes=(400,))

    def _replace_deactivated(self, email: str, full_name: str, old_id: str) -> str:
        """The email belongs to a DEACTIVATED chat user (a deleted member's old account whose scrub did not run).
        Never link a new member to it (audit H4): free the email by moving the old account to a tombstone address,
        then create a fresh user. If the engine refuses the email change, create the fresh user under a plus-address
        of the same mailbox instead (mail still arrives; chat single sign-on matching by email is then off for it)."""
        if self._change_email(old_id, tombstone_email(old_id)):
            resp = self._post_user(email, full_name)
            if resp.get("result") == "success":
                return str(resp["user_id"])
        local, _, domain = email.partition("@")
        resp = self._post_user(f"{local}+agora-{secrets.token_hex(4)}@{domain}", full_name)
        if resp.get("result") == "success":
            log.warning("chat email reused by a deactivated user: created a fresh user under a plus-address")
            return str(resp["user_id"])
        raise BridgeError("zulip create_user (email held by a deactivated user)", 400, str(resp.get("msg", ""))[:200])

    def _change_email(self, zulip_user_id: str, new_email: str) -> bool:
        """PATCH /users/{id} {email}: Zulip 10+ (admin with can_change_user_emails). [UNVERIFIED live]"""
        resp = self._call("PATCH", f"/users/{zulip_user_id}", data={"email": new_email}, ok_codes=(400, 403))
        return resp.get("result") == "success"

    def scrub_user(self, zulip_user_id: str, *, tombstone: str | None = None, name: str = "Deleted user",
                   delete_messages: bool = False, max_messages: int = 5000) -> dict[str, Any]:
        """Account erasure (audit H4): rename, move the email to a tombstone address (frees it for re-registration),
        optionally delete the user's messages the bot can see, then deactivate. Idempotent. Returns what was done."""
        out: dict[str, Any] = {"renamed": False, "email_changed": False, "messages_deleted": 0}
        self._call("PATCH", f"/users/{zulip_user_id}", data={"full_name": name}, ok_codes=(400,))
        out["renamed"] = True
        out["email_changed"] = self._change_email(zulip_user_id, tombstone or tombstone_email(zulip_user_id))
        if delete_messages:
            out["messages_deleted"] = self._delete_messages_by(zulip_user_id, max_messages)
        self.deactivate_user(zulip_user_id)
        return out

    def _delete_messages_by(self, zulip_user_id: str, limit: int) -> int:
        done = 0
        while done < limit:
            batch = self._call("GET", "/messages", params={
                "anchor": "newest", "num_before": 100, "num_after": 0,
                "narrow": json.dumps([{"operator": "sender", "operand": int(zulip_user_id)}])}).get("messages", [])
            if not batch:
                break
            deleted = 0
            for m in batch:
                if self._call("DELETE", f"/messages/{m['id']}", ok_codes=(400, 404)).get("result") == "success":
                    deleted += 1
            if not deleted:  # the bot may not delete these (or cannot see others): stop instead of looping
                break
            done += deleted
        return done

    def update_profile(self, zulip_user_id: str, fields: dict[str, Any]) -> None:
        data: dict[str, Any] = {}
        name = fields.get("full_name") or fields.get("display_name")
        if name:
            data["full_name"] = name
        if "profile_data" in fields:  # custom profile fields: list of {"id": int, "value": str}
            data["profile_data"] = fields["profile_data"]
        else:  # profile module sends bio/research: map to custom field ids from AGORA_ZULIP_FIELD_IDS="bio=1,research=2"
            import json
            import os

            ids = dict(p.split("=", 1) for p in os.environ.get("AGORA_ZULIP_FIELD_IDS", "").split(",") if "=" in p)
            pd = [{"id": int(ids[k]), "value": str(fields[k])[:1000]} for k in ("bio", "research") if k in fields and k in ids]
            if pd:
                data["profile_data"] = json.dumps(pd)
        if data:
            self._call("PATCH", f"/users/{zulip_user_id}", data=data)

    def deactivate_user(self, zulip_user_id: str) -> None:
        self._call("DELETE", f"/users/{zulip_user_id}", ok_codes=(400,))  # 400 when already deactivated

    def reactivate_user(self, zulip_user_id: str) -> None:
        self._call("POST", f"/users/{zulip_user_id}/reactivate", ok_codes=(400,))

    def create_bot(self, owner_zulip_user_id: str | None, name: str, short_name: str) -> dict[str, str]:
        resp = self._call("POST", "/bots", client=self._admin_client, ok_codes=(400,),
                          data={"full_name": name, "short_name": short_name, "bot_type": 1})
        if resp.get("result") == "error" and "already in use" in str(resp.get("msg", "")):
            # Bot names are unique per organization (e.g. every group's "Group Assistant (AI)"): add a short tag.
            name = f"{name} [{short_name[-6:]}]"
            resp = self._call("POST", "/bots", client=self._admin_client,
                              data={"full_name": name, "short_name": short_name, "bot_type": 1})
        elif resp.get("result") == "error":
            raise BridgeError("zulip POST /bots", 400, str(resp.get("msg", ""))[:200])
        bot_id = str(resp.get("user_id") or "")
        api_key = str(resp.get("api_key") or "")
        email = str(resp.get("email") or "")
        if not (bot_id and api_key):  # unverified: older servers return only a subset
            for b in self._call("GET", "/bots", client=self._admin_client).get("bots", []):
                if b.get("full_name") == name or b.get("email", "").startswith(short_name):
                    bot_id, api_key, email = str(b["user_id"]), b.get("api_key", ""), b.get("email", "")
        if bot_id and not email:  # Zulip 11.6's POST /bots reply has user_id and api_key but no email
            email = str(self._call("GET", f"/users/{bot_id}")["user"].get("email") or "")
        if owner_zulip_user_id and bot_id:  # best effort: the bot stays owned by the admin otherwise
            try:
                self._call("PATCH", f"/bots/{bot_id}", client=self._admin_client,
                           data={"bot_owner_id": owner_zulip_user_id})
            except BridgeError:
                log.warning("could not set bot owner")
        self.register_bot_key(bot_id, email, api_key)
        return {"user_id": bot_id, "email": email, "api_key": api_key}

    def register_bot_key(self, bot_id: str, email: str, api_key: str) -> None:
        if api_key:
            for key in (bot_id, email):
                if key:
                    self.bot_keys[key] = (email, api_key)

    # ---- conversations
    @staticmethod
    def _parse_dm(conversation_id: str) -> list[int]:
        return [int(x) for x in conversation_id.removeprefix("dm:").split(",") if x]

    def open_dm(self, zulip_user_ids: list[str], first_message: str) -> str:
        ids = sorted({int(i) for i in zulip_user_ids} | {int(self._my_id())})
        self._call("POST", "/messages", data={"type": "direct", "to": ids, "content": first_message})
        return "dm:" + ",".join(str(i) for i in ids)

    def create_private_channel(self, name: str, member_zulip_user_ids: list[str], description: str = "") -> str:
        """`name` is the group's human name (any length, not unique). The engine channel gets a unique name within
        the engine's 60-character limit (`channel_name`) and the human name leads its description; callers keep the
        returned channel id, never the name. Refuses to reuse an existing channel."""
        # The bridge bot subscribes itself: Zulip hides a private channel from non-subscribers (admins included),
        # so without this it could not look the channel up, post to it or read it.
        members = sorted({int(i) for i in member_zulip_user_ids} | {int(self._my_id())} | set(self._webhook_bot_ids()))
        engine_name = channel_name(name)
        desc = (f"{name}: {description}" if description else name)[:CHANNEL_DESCRIPTION_MAX]
        resp = self._call("POST", "/users/me/subscriptions", data={
            "subscriptions": [{"name": engine_name, "description": desc}], "principals": members,
            "invite_only": True, "history_public_to_subscribers": True})
        already = resp.get("already_subscribed") or {}
        if already.get(self._my_id()) or already.get(self.bot_email):  # the channel existed before this call
            raise BridgeError("zulip create_private_channel", 409, f"channel {engine_name!r} already exists")
        sid = str(self._call("GET", "/get_stream_id", params={"stream": engine_name})["stream_id"])
        self._stream_names[sid] = engine_name
        return sid

    def _webhook_bot_ids(self) -> list[int]:
        """The outgoing-webhook bot joins every group channel so @-mentioning it there reaches Agora at once."""
        from .inbound import zulip_webhook_bot_email

        email = zulip_webhook_bot_email()
        if not email:
            return []
        if email not in self._user_ids:
            try:
                self._user_ids[email] = int(self._call("GET", f"/users/{email}")["user"]["user_id"])
            except (BridgeError, KeyError, ValueError):
                log.warning("outgoing-webhook bot not found; group channels are created without it")
                return []
        return [self._user_ids[email]]

    def subscribe_webhook_bot(self, channel_ids: list[str]) -> int:
        """Backfill: subscribe the outgoing-webhook bot to existing channels (idempotent). Returns channels touched."""
        ids = self._webhook_bot_ids()
        n = 0
        for cid in channel_ids:
            if ids and cid:
                self.add_channel_members(cid, [str(i) for i in ids])
                n += 1
        return n

    def bot_user_id(self) -> str:
        return self._my_id()

    def messages_after(self, anchor_id: str | None, limit: int = 200) -> list[dict[str, Any]]:
        """Raw engine messages (rendered HTML content) the bridge bot can see, oldest first, newer than `anchor_id`.
        `None` returns only the newest message (to start a cursor). Every group channel is visible to the bot."""
        params: dict[str, Any] = {"apply_markdown": "true", "client_gravatar": "true", "narrow": "[]"}
        if anchor_id is None:
            params |= {"anchor": "newest", "num_before": 1, "num_after": 0}
        else:
            params |= {"anchor": str(anchor_id), "num_before": 0, "num_after": limit, "include_anchor": "false"}
        return list(self._call("GET", "/messages", params=params).get("messages", []))

    def _stream_name(self, channel_id: str) -> str:
        if channel_id not in self._stream_names:
            self._stream_names[channel_id] = self._call("GET", f"/streams/{channel_id}")["stream"]["name"]
        return self._stream_names[channel_id]

    def add_channel_members(self, channel_id: str, zulip_user_ids: list[str]) -> None:
        self._call("POST", "/users/me/subscriptions", data={
            "subscriptions": [{"name": self._stream_name(channel_id)}], "principals": [int(i) for i in zulip_user_ids]})

    def remove_channel_members(self, channel_id: str, zulip_user_ids: list[str]) -> None:
        ids = [int(i) for i in zulip_user_ids if str(i) != self._my_id()]  # never drop the bridge bot itself
        if ids:
            self._call("DELETE", "/users/me/subscriptions", data={
                "subscriptions": [self._stream_name(channel_id)], "principals": ids})

    def _sender(self, as_bot: str | None, content: str) -> tuple[httpx.Client | None, str]:
        if not as_bot:
            return None, content
        if as_bot in self.bot_keys:
            return self._make_client(self.bot_keys[as_bot]), content
        # Unknown bot key: post as the bridge bot but label the author so an AI is never anonymous.
        return None, f"**[{as_bot}]** {content}"

    def send_channel_message(self, channel_id: str, topic: str, content: str, as_bot: str | None = None) -> str:
        client, content = self._sender(as_bot, content)
        resp = self._call("POST", "/messages", client=client, data={
            "type": "stream", "to": int(channel_id), "topic": topic, "content": content})
        return str(resp["id"])

    def send_dm(self, conversation_id: str, content: str, as_bot: str | None = None) -> str:
        client, content = self._sender(as_bot, content)
        resp = self._call("POST", "/messages", client=client, data={
            "type": "direct", "to": self._parse_dm(conversation_id), "content": content})
        return str(resp["id"])

    def delete_message(self, message_id: str) -> None:
        self._call("DELETE", f"/messages/{message_id}", ok_codes=(400,))

    def send_as_user(self, zulip_user_id: str, conversation_id: str, content: str, topic: str | None = None) -> str:
        """No per-user key is stored, so the bridge bot posts with the human author named (never anonymous)."""
        key = getattr(self, "user_keys", {}).get(zulip_user_id)
        client = self._make_client(key) if key else None
        if client is None:
            content = f"**{zulip_user_id}** (via Agora): {content}"
        if conversation_id.startswith("dm:"):
            data: dict[str, Any] = {"type": "direct", "to": self._parse_dm(conversation_id), "content": content}
        else:
            data = {"type": "stream", "to": int(conversation_id), "topic": topic or "general", "content": content}
        return str(self._call("POST", "/messages", client=client, data=data)["id"])

    def get_messages(self, channel_id: str, topic: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        if channel_id.startswith("dm:"):
            narrow: list[dict[str, Any]] = [{"operator": "dm", "operand": self._parse_dm(channel_id)}]
        else:
            narrow = [{"operator": "stream", "operand": self._stream_name(channel_id)}]
            if topic:
                narrow.append({"operator": "topic", "operand": topic})
        body = self._call("GET", "/messages", params={
            "anchor": "newest", "num_before": limit, "num_after": 0, "apply_markdown": "false",
            "narrow": json.dumps(narrow)})
        return [{"id": str(m["id"]), "sender_id": str(m["sender_id"]), "sender_name": m.get("sender_full_name", ""),
                 "content": m.get("content", ""), "timestamp": m.get("timestamp"), "topic": m.get("subject") or None}
                for m in body.get("messages", [])]

    def search_messages(self, zulip_user_id: str, query: str, limit: int = 20) -> list[dict[str, Any]]:
        """Full-text search of the member's OWN messages (GET /messages with a `search` narrow). Zulip scopes results
        to the authenticated user, so this needs that member's own key (`user_keys`); without one it returns []
        rather than searching as the bridge bot, whose view is not the member's."""
        key = getattr(self, "user_keys", {}).get(zulip_user_id)
        if not key or not (query or "").strip():
            return []
        body = self._call("GET", "/messages", client=self._make_client(key), params={
            "anchor": "newest", "num_before": max(1, min(limit, 100)), "num_after": 0, "apply_markdown": "false",
            "narrow": json.dumps([{"operator": "search", "operand": query.strip()}])})
        out = []
        for m in reversed(body.get("messages", [])):
            if m.get("type") == "stream":
                conv = str(m.get("stream_id", ""))
            else:
                ids = sorted(int(r["id"]) for r in (m.get("display_recipient") or []) if isinstance(r, dict) and "id" in r)
                conv = "dm:" + ",".join(str(i) for i in ids)
            out.append({"id": str(m["id"]), "sender_id": str(m["sender_id"]), "sender_name": m.get("sender_full_name", ""),
                        "content": m.get("content", ""), "timestamp": m.get("timestamp"), "topic": m.get("subject") or None,
                        "conversation_id": conv})
        return out[:limit]

    def set_muted(self, zulip_user_id: str, muted_zulip_user_id: str, muted: bool) -> None:
        """Zulip mutes are per-user and there is no admin API to set them for someone else.

        Blocks are enforced on the Agora side (moderation.api.is_blocked gates DMs and requests). When the
        user's own client key is not available this is a logged no-op.
        """
        log.info("set_muted not applied on Zulip (no admin endpoint); enforced by Agora")

    # ---- realm safety settings (chat safety lane; read by realm_policy.py). Kept separate from user calls.
    def realm_state(self, keys: list[str]) -> dict[str, Any]:
        """Current realm settings `keys` (without the `realm_` prefix), the user groups (system groups included) and
        the bridge bot's id. Read with `POST /register` + `fetch_event_types` (the documented way to read realm
        settings); the event queue it opens is deleted at once."""
        body = self._call("POST", "/register", data={"fetch_event_types": ["realm", "realm_user_groups"],
                                                     "event_types": ["realm"]})
        if body.get("queue_id"):
            try:
                self._call("DELETE", "/events", params={"queue_id": body["queue_id"]}, ok_codes=(400, 404))
            except BridgeError:
                log.info("could not delete the settings-read event queue (it expires on its own)")
        groups = [{"id": int(g["id"]), "name": str(g.get("name", "")), "members": [int(m) for m in g.get("members", [])],
                   "direct_subgroup_ids": [int(s) for s in g.get("direct_subgroup_ids", g.get("subgroups", []))]}
                  for g in body.get("realm_user_groups", []) if "id" in g]
        return {"settings": {k: body.get(f"realm_{k}") for k in keys}, "groups": groups, "bot_user_id": int(self._my_id())}

    def update_realm(self, changes: dict[str, Any]) -> None:
        """`PATCH /realm` as the human realm admin (`admin_auth`; `invite_required` needs an organization owner).
        Group settings are sent as given (`{"new": <group id>}` on current servers)."""
        if changes:
            self._call("PATCH", "/realm", data=changes, client=self._admin_client)
