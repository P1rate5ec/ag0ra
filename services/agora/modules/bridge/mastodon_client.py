"""Real SocialBridge: Mastodon REST + admin API over httpx.

Auth model (see README): an admin token (scopes admin:read admin:write) suspends/approves/deletes accounts and reads;
everything done "as" a user (post, follow, timeline) uses that user's own OAuth token, kept in `TokenStore`. Users'
accounts are created by Mastodon at their first Keycloak sign-in; Agora gets their token through Mastodon's normal
OAuth consent (`authorize_url` + `link_account`, PKCE) with Agora's registered OAuth app (LIVE-002).
"""
from __future__ import annotations

import html
import logging
import os
import re
import secrets
from typing import Any
from urllib.parse import urlencode

import httpx

from agora.core.config import get_settings

from .http import BridgeError, error_detail
from .token_store import DbTokenStore, TokenStore

log = logging.getLogger("agora.bridge.mastodon")
_TAG = re.compile(r"<[^>]+>")
_BR = re.compile(r"<br\s*/?>|</p>", re.IGNORECASE)


def html_to_text(content: str) -> str:
    return html.unescape(_TAG.sub("", _BR.sub("\n", content or ""))).strip()


def normalize_status(s: dict[str, Any]) -> dict[str, Any]:
    return {"id": str(s["id"]), "account_id": str((s.get("account") or {}).get("id", "")), "text": html_to_text(s.get("content", "")),
            "created_at": s.get("created_at"), "replies": s.get("replies_count", 0), "reblogs": s.get("reblogs_count", 0),
            "favourites": s.get("favourites_count", 0), "url": s.get("url") or s.get("uri") or ""}


class MastodonBridge:
    def __init__(self, base_url: str, admin_token: str, token_store: TokenStore, app_token: str | None = None,
                 transport: httpx.BaseTransport | None = None, *, public_url: str = "", oauth_client_id: str = "",
                 oauth_client_secret: str = "", oauth_scopes: str = "read write"):
        self.base_url = base_url.rstrip("/")
        self.public_url = (public_url or base_url).rstrip("/")  # what the member's browser opens
        self.oauth_client_id = oauth_client_id
        self.oauth_client_secret = oauth_client_secret
        self.oauth_scopes = oauth_scopes
        self.admin_token = admin_token
        self.app_token = app_token or admin_token  # unverified: registration needs an app token with write:accounts
        self.tokens = token_store
        self._client = httpx.Client(base_url=self.base_url, transport=transport, timeout=15.0)

    @classmethod
    def from_settings(cls) -> MastodonBridge:
        s = get_settings()
        return cls(s.mastodon_url, s.mastodon_admin_token, DbTokenStore(), app_token=os.environ.get("AGORA_MASTODON_APP_TOKEN"),
                   public_url=s.mastodon_public_url, oauth_client_id=s.mastodon_oauth_client_id,
                   oauth_client_secret=s.mastodon_oauth_client_secret, oauth_scopes=s.mastodon_oauth_scopes)

    def _call(self, method: str, path: str, token: str, *, data: dict | None = None, params: dict | None = None,
              headers: dict | None = None, ok_codes: tuple[int, ...] = ()) -> Any:
        h = {"Authorization": f"Bearer {token}", **(headers or {})}
        resp = self._client.request(method, path, data=data, params=params, headers=h)
        if resp.status_code >= 400 and resp.status_code not in ok_codes:
            raise BridgeError(f"mastodon {method} {path}", resp.status_code, error_detail(resp))
        return resp.json() if resp.content else {}

    def _user_token(self, account_id: str) -> str:
        tok = self.tokens.get(account_id)
        if not tok:
            raise BridgeError(f"mastodon: no user token stored for account {account_id}")
        return tok

    def _admin(self, method: str, path: str, **kw: Any) -> Any:
        return self._call(method, path, self.admin_token, **kw)

    # ---- linking a member's own account (created by Mastodon at their first SSO sign-in)
    def authorize_url(self, state: str, code_challenge: str, redirect_uri: str) -> str:
        if not self.oauth_client_id:
            raise BridgeError("mastodon authorize_url", detail="AGORA_MASTODON_OAUTH_CLIENT_ID is not set")
        q = urlencode({"client_id": self.oauth_client_id, "response_type": "code", "redirect_uri": redirect_uri,
                       "scope": self.oauth_scopes, "state": state, "code_challenge": code_challenge,
                       "code_challenge_method": "S256"})
        return f"{self.public_url}/oauth/authorize?{q}"

    def link_account(self, code: str, code_verifier: str, redirect_uri: str, expected_email: str | None = None) -> dict[str, Any]:
        resp = self._client.post("/oauth/token", data={
            "grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri, "code_verifier": code_verifier,
            "client_id": self.oauth_client_id, "client_secret": self.oauth_client_secret, "scope": self.oauth_scopes})
        if resp.status_code >= 400:
            raise BridgeError("mastodon token exchange", resp.status_code, error_detail(resp))
        token = resp.json().get("access_token")
        if not token:
            raise BridgeError("mastodon token exchange", resp.status_code, "no access_token")
        me = self._call("GET", "/api/v1/accounts/verify_credentials", token)
        account_id = str(me["id"])
        email = None
        try:  # the account's e-mail (from Keycloak) proves whose account it is; only the admin API shows it
            email = self._admin("GET", f"/api/v1/admin/accounts/{account_id}", ok_codes=(403, 404)).get("email")
        except BridgeError:
            log.warning("could not read the e-mail of a mastodon account being linked")
        matches = bool(email) and (expected_email is None or email.strip().lower() == expected_email.strip().lower())
        if matches:
            self.tokens.set(account_id, token)
        else:  # someone else's account (or unprovable): keep nothing, revoke the token (best effort)
            self._client.post("/oauth/revoke", data={"token": token, "client_id": self.oauth_client_id,
                                                     "client_secret": self.oauth_client_secret})
        return {"account_id": account_id, "username": me.get("username", ""), "email": email, "email_matches": matches}

    # ---- accounts
    def create_account(self, username: str, email: str, display_name: str) -> str:
        """Deprecated: API sign-up is closed on the real stack (OMNIAUTH_ONLY=true, LIVE-002). Not used to provision."""
        reg = self._call("POST", "/api/v1/accounts", self.app_token, ok_codes=(422,), data={
            "username": username, "email": email, "password": secrets.token_urlsafe(32), "agreement": "true", "locale": "en",
            "reason": "Agora account"})
        if "access_token" not in reg:
            # Retry-safe: an earlier attempt may have created it. Look it up.
            found = self._call("GET", "/api/v1/accounts/lookup", self.admin_token, params={"acct": username}, ok_codes=(404,))
            if found.get("id"):
                return str(found["id"])
            raise BridgeError("mastodon create_account", 422, str(reg.get("error", ""))[:200])
        token = reg["access_token"]
        me = self._call("GET", "/api/v1/accounts/verify_credentials", token)
        account_id = str(me["id"])
        self.tokens.set(account_id, token)
        try:  # approve if the instance requires approval; unverified; a failure here is not fatal
            self._admin("POST", f"/api/v1/admin/accounts/{account_id}/approve", ok_codes=(403, 404, 422))
        except BridgeError:
            log.warning("could not approve mastodon account")
        if display_name:
            self.update_profile(account_id, {"display_name": display_name})
        return account_id

    def update_profile(self, account_id: str, fields: dict[str, Any]) -> None:
        allowed = {k: v for k, v in fields.items() if k in ("display_name", "note", "locked", "bot", "discoverable")}
        if "bio" in fields:
            allowed["note"] = fields["bio"]
        # Profile metadata (max 4 on stock Mastodon): [{"name", "value"}] -> fields_attributes[i][name|value]
        for i, f in enumerate((fields.get("fields") or [])[:4]):
            if isinstance(f, dict) and f.get("name"):
                allowed[f"fields_attributes[{i}][name]"] = str(f["name"])[:255]
                allowed[f"fields_attributes[{i}][value]"] = str(f.get("value", ""))[:255]
        if allowed:
            self._call("PATCH", "/api/v1/accounts/update_credentials", self._user_token(account_id),
                       data={k: (str(v).lower() if isinstance(v, bool) else v) for k, v in allowed.items()})

    def suspend_account(self, account_id: str) -> None:
        self._admin("POST", f"/api/v1/admin/accounts/{account_id}/action", data={"type": "suspend"})

    def unsuspend_account(self, account_id: str) -> None:
        self._admin("POST", f"/api/v1/admin/accounts/{account_id}/unsuspend", ok_codes=(403,))

    def delete_account(self, account_id: str) -> None:
        # Mastodon only deletes data of a suspended account.
        self.suspend_account(account_id)
        self._admin("DELETE", f"/api/v1/admin/accounts/{account_id}", ok_codes=(404,))
        self.tokens.delete(account_id)

    # ---- statuses and graph (as the user)
    def post_status(self, account_id: str, text: str, visibility: str = "public", in_reply_to: str | None = None) -> str:
        data: dict[str, Any] = {"status": text, "visibility": visibility}
        if in_reply_to:
            data["in_reply_to_id"] = in_reply_to
        out = self._call("POST", "/api/v1/statuses", self._user_token(account_id), data=data,
                         headers={"Idempotency-Key": secrets.token_hex(16)})
        return str(out["id"])

    def follow(self, account_id: str, target_account_id: str) -> None:
        self._call("POST", f"/api/v1/accounts/{target_account_id}/follow", self._user_token(account_id))

    def unfollow(self, account_id: str, target_account_id: str) -> None:
        self._call("POST", f"/api/v1/accounts/{target_account_id}/unfollow", self._user_token(account_id))

    def block(self, account_id: str, target_account_id: str) -> None:
        self._call("POST", f"/api/v1/accounts/{target_account_id}/block", self._user_token(account_id))

    def unblock(self, account_id: str, target_account_id: str) -> None:
        self._call("POST", f"/api/v1/accounts/{target_account_id}/unblock", self._user_token(account_id))

    # Optional safety calls (callers use getattr). UNVERIFIED against a live engine: endpoints per Mastodon docs 4.x.
    def mute(self, account_id: str, target_account_id: str) -> None:
        self._call("POST", f"/api/v1/accounts/{target_account_id}/mute", self._user_token(account_id))

    def unmute(self, account_id: str, target_account_id: str) -> None:
        self._call("POST", f"/api/v1/accounts/{target_account_id}/unmute", self._user_token(account_id))

    FILTER_PREFIX = "Agora muted: "

    def set_filters(self, account_id: str, words: list[dict[str, Any]]) -> None:
        """Replace the Agora-managed filters with one filter per muted phrase ({"phrase", "expires_in": seconds|None}).
        Filters the member made themselves in the engine are left alone (matched by title prefix)."""
        tok = self._user_token(account_id)
        for f in self._call("GET", "/api/v2/filters", tok) or []:
            if str(f.get("title", "")).startswith(self.FILTER_PREFIX):
                self._call("DELETE", f"/api/v2/filters/{f['id']}", tok, ok_codes=(404,))
        for w in words:
            data: dict[str, Any] = {"title": (self.FILTER_PREFIX + w["phrase"])[:100], "filter_action": "hide",
                                    "context[]": ["home", "public", "thread", "notifications"],
                                    "keywords_attributes[][keyword]": w["phrase"], "keywords_attributes[][whole_word]": "true"}
            if w.get("expires_in"):
                data["expires_in"] = int(w["expires_in"])
            self._call("POST", "/api/v2/filters", tok, data=data)

    def delete_status(self, status_id: str, account_id: str | None = None) -> None:
        tok =self.tokens.get(account_id) if account_id else None
        if tok:  # the author's own token: the only status delete the engine offers (verified live, LIVE-0xx)
            self._call("DELETE", f"/api/v1/statuses/{status_id}", tok, ok_codes=(404,))
        else:  # UNVERIFIED: Mastodon only lets the author delete; admins act via reports. Kept best-effort.
            self._admin("DELETE", f"/api/v1/statuses/{status_id}", ok_codes=(404,))

    def following(self, account_id: str) -> list[str]:
        out = self._call("GET", f"/api/v1/accounts/{account_id}/following", self._user_token(account_id), params={"limit": 80})
        return [str(a["id"]) for a in out]

    def home_timeline(self, account_id: str, limit: int = 40, max_id: str | None = None) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"limit": min(limit, 40)}
        if max_id:
            params["max_id"] = max_id
        return [normalize_status(s) for s in self._call("GET", "/api/v1/timelines/home", self._user_token(account_id), params=params)]

    def public_timeline(self, limit: int = 40, max_id: str | None = None) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"limit": min(limit, 40), "local": "true"}
        if max_id:
            params["max_id"] = max_id
        # The stack sets DISALLOW_UNAUTHENTICATED_API_ACCESS=true, so an app (client-credentials) token gets 401 on
        # reads; the bridge reads as its admin user. Verified against a live Mastodon 4.7.3.
        return [normalize_status(s) for s in self._call("GET", "/api/v1/timelines/public", self.admin_token, params=params)]

    def get_status(self, status_id: str) -> dict[str, Any] | None:
        out = self._call("GET", f"/api/v1/statuses/{status_id}", self.admin_token, ok_codes=(404,))
        return normalize_status(out) if out.get("id") else None

    def search_statuses(self, query: str, limit: int = 20, account_id: str | None = None) -> list[dict[str, Any]]:
        """GET /api/v2/search?type=statuses, as the member when their token is stored, else as the bridge admin.
        Without the engine's full-text index, search only covers statuses the searching account wrote or interacted
        with. Each result carries "visibility" so callers can keep public statuses only."""
        token = (self.tokens.get(account_id) if account_id else None) or self.admin_token
        out = self._call("GET", "/api/v2/search", token, params={
            "q": query, "type": "statuses", "limit": max(1, min(limit, 40)), "resolve": "false"})
        return [{**normalize_status(s), "visibility": s.get("visibility", "public")} for s in (out or {}).get("statuses", [])]

    def notifications(self, account_id: str, since_id: str | None = None, types: tuple[str, ...] = ("follow", "mention"),
                      limit: int = 30) -> list[dict[str, Any]]:
        """The member's own notifications (their token), newest first, newer than `since_id`. Each:
        {"id", "type", "created_at", "account_id", "acct", "status_id"|None, "text", "url"}."""
        params: list[tuple[str, Any]] = [("limit", min(limit, 80))] + [("types[]", t) for t in types]
        if since_id:
            params.append(("since_id", since_id))
        out = []
        for n in self._call("GET", "/api/v1/notifications", self._user_token(account_id), params=params):
            acc, st = n.get("account") or {}, n.get("status") or {}
            out.append({"id": str(n["id"]), "type": n.get("type", ""), "created_at": n.get("created_at"),
                        "account_id": str(acc.get("id", "")), "acct": acc.get("acct", ""),
                        "status_id": str(st["id"]) if st.get("id") else None,
                        "text": html_to_text(st.get("content", "")) if st else "", "url": st.get("url") or ""})
        return out
