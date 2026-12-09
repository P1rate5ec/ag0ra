"""Keycloak admin REST client (sessions, credentials, user deletion for account erasure) and an in-memory fake.

Settings (read here, not in core config): AGORA_KEYCLOAK_ADMIN_URL (server base, e.g. http://keycloak:8080),
AGORA_KEYCLOAK_ADMIN_REALM (default "agora"), AGORA_KEYCLOAK_ADMIN_CLIENT_ID, AGORA_KEYCLOAK_ADMIN_CLIENT_SECRET,
and optional AGORA_KEYCLOAK_ADMIN_TOKEN_REALM: the realm the client lives in and gets its token from (default: the
same realm; normally leave it empty). Keycloak 26 admin calls need the client's default scope kc-admin-api (admin API
audience), or every call is 401; see infra/keycloak/CHANGES-security.md step 5.
The client is a confidential client in the agora realm with a service account holding realm-management roles
view-users + manage-users (see infra/keycloak/CHANGES-security.md). Unset URL = the fake (tests, dev).
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import urlencode

import httpx

# Event types the poller reads (LOGIN for new-sign-in alerts, credential changes, and REGISTER/DELETE_ACCOUNT so the
# account module also learns of them when no webhook listener is installed).
EVENT_TYPES = ("LOGIN", "REGISTER", "DELETE_ACCOUNT", "UPDATE_PASSWORD", "RESET_PASSWORD", "UPDATE_TOTP",
               "REMOVE_TOTP", "UPDATE_CREDENTIAL", "REMOVE_CREDENTIAL")
CREDENTIAL_TYPES = ("password", "otp", "webauthn", "webauthn-passwordless", "recovery-authn-codes")


class KeycloakUnavailable(Exception):
    """The sign-in service could not be reached or refused the admin call."""


class KeycloakAdminLike(Protocol):
    def list_sessions(self, sub: str) -> list[dict[str, Any]]: ...
    def delete_session(self, session_id: str) -> None: ...
    def logout_all(self, sub: str) -> None: ...
    def list_credentials(self, sub: str) -> list[dict[str, Any]]: ...
    def delete_user(self, sub: str) -> None: ...
    def list_events(self, date_from: str, first: int, max_results: int) -> list[dict[str, Any]]: ...


def _session(raw: dict[str, Any]) -> dict[str, Any]:
    """Keep only what Agora shows: id, start/last access (ms), client names. Drops ipAddress and username."""
    clients = raw.get("clients") or {}
    names = sorted(str(v) for v in clients.values()) if isinstance(clients, dict) else []
    return {"id": str(raw.get("id", "")), "start": raw.get("start"), "last_access": raw.get("lastAccess"),
            "clients": names}


def _credential(raw: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"type": str(raw.get("type", "")), "created": raw.get("createdDate")}
    if out["type"] == "recovery-authn-codes":  # credentialData {"remainingCodes", "totalCodes", ...} [UNVERIFIED]
        try:
            data = json.loads(raw.get("credentialData") or "{}")
            if isinstance(data.get("remainingCodes"), int):
                out["remaining"] = data["remainingCodes"]
        except (TypeError, ValueError):
            pass
    return out


class KeycloakAdmin:
    def __init__(self, base_url: str, realm: str, client_id: str, client_secret: str,
                 transport: httpx.BaseTransport | None = None, timeout: float = 5.0, token_realm: str = "") -> None:
        self.base, self.realm = base_url.rstrip("/"), realm
        self.token_realm = token_realm or realm
        self.client_id, self.client_secret = client_id, client_secret
        self._http = httpx.Client(transport=transport, timeout=timeout)
        self._token: str = ""
        self._token_exp: float = 0.0

    def _get_token(self) -> str:
        if self._token and time.monotonic() < self._token_exp - 30:
            return self._token
        try:
            r = self._http.post(f"{self.base}/realms/{self.token_realm}/protocol/openid-connect/token",
                                data={"grant_type": "client_credentials", "client_id": self.client_id,
                                      "client_secret": self.client_secret})
        except httpx.HTTPError as exc:
            raise KeycloakUnavailable(type(exc).__name__) from exc
        if r.status_code != 200:
            raise KeycloakUnavailable(f"token {r.status_code}")
        body = r.json()
        self._token = str(body.get("access_token", ""))
        self._token_exp = time.monotonic() + float(body.get("expires_in", 60))
        return self._token

    def _call(self, method: str, path: str, body: Any = None) -> Any:
        url = f"{self.base}/admin/realms/{self.realm}{path}"
        try:
            r = self._http.request(method, url, headers={"Authorization": f"Bearer {self._get_token()}"},
                                   **({"json": body} if body is not None else {}))
        except httpx.HTTPError as exc:
            raise KeycloakUnavailable(type(exc).__name__) from exc
        if r.status_code == 404:
            return None
        if r.status_code == 401:
            self._token, self._token_exp = "", 0.0  # get a fresh token next time
        if r.status_code >= 400:
            raise KeycloakUnavailable(f"{method} {r.status_code}")
        return r.json() if r.content else None

    def list_sessions(self, sub: str) -> list[dict[str, Any]]:
        return [_session(s) for s in (self._call("GET", f"/users/{sub}/sessions") or [])]

    def delete_session(self, session_id: str) -> None:
        self._call("DELETE", f"/sessions/{session_id}")

    def logout_all(self, sub: str) -> None:
        self._call("POST", f"/users/{sub}/logout")

    def list_credentials(self, sub: str) -> list[dict[str, Any]]:
        return [_credential(c) for c in (self._call("GET", f"/users/{sub}/credentials") or [])]

    def list_events(self, date_from: str, first: int, max_results: int) -> list[dict[str, Any]]:
        """Stored user events of the realm (newest first), for sign-in alerts without an event-listener SPI (audit
        N16). Needs realm-management view-events on the service account and eventsEnabled with the types below."""
        q = urlencode([("dateFrom", date_from), ("first", first), ("max", max_results)]
                      + [("type", t) for t in EVENT_TYPES])
        return list(self._call("GET", f"/events?{q}") or [])

    def delete_user(self, sub: str) -> None:
        """Delete the sign-in identity (email, credentials, linked ORCID/Google/Apple) for account erasure.
        Idempotent: a user already gone (404) counts as deleted. Needs realm-management manage-users."""
        self._call("DELETE", f"/users/{sub}")

    def has_realm_role(self, sub: str, role: str) -> bool:
        """Directly assigned realm role? (GET /users/{id}/role-mappings/realm). A user that does not exist: False."""
        return any(r.get("name") == role for r in (self._call("GET", f"/users/{sub}/role-mappings/realm") or []))

    def set_realm_role(self, sub: str, role: str, on: bool) -> bool:
        """Grant (on) or remove a realm role. Idempotent; returns whether a change was made. A user that does not
        exist is no change. The role representation comes from the user's own "available"/"assigned" lists, which
        manage-users/view-users cover (no view-realm needed) [UNVERIFIED against a live Keycloak 26]."""
        if self._call("GET", f"/users/{sub}") is None:
            return False
        path = f"/users/{sub}/role-mappings/realm"
        if on:
            rep = [r for r in (self._call("GET", path + "/available") or []) if r.get("name") == role]
            if not rep:
                if self.has_realm_role(sub, role):
                    return False  # already assigned
                raise KeycloakUnavailable(f"realm role {role} missing")  # retried, then dead: visible to staff
            self._call("POST", path, rep)
            return True
        rep = [r for r in (self._call("GET", path) or []) if r.get("name") == role]
        if not rep:
            return False
        self._call("DELETE", path, rep)
        return True


@dataclass
class FakeKeycloakAdmin:
    """In-memory stand-in. Unknown users start with one password credential and one web session."""
    sessions: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    credentials: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    seed: bool = True
    deleted: set[str] = field(default_factory=set)
    events: list[dict[str, Any]] = field(default_factory=list)  # Keycloak event representations, any order
    roles: dict[str, set[str]] = field(default_factory=dict)

    def _ensure(self, sub: str) -> None:
        if sub in self.sessions or not self.seed:
            self.sessions.setdefault(sub, [])
            self.credentials.setdefault(sub, [])
            return
        now = int(time.time() * 1000)
        self.sessions[sub] = [{"id": f"fake-{sub}-1", "start": now - 3_600_000, "last_access": now,
                               "clients": ["agora-web"]}]
        self.credentials.setdefault(sub, [{"type": "password", "created": now - 86_400_000}])

    def list_sessions(self, sub: str) -> list[dict[str, Any]]:
        self._ensure(sub)
        return [dict(s) for s in self.sessions[sub]]

    def delete_session(self, session_id: str) -> None:
        for sub, items in self.sessions.items():
            self.sessions[sub] = [s for s in items if s["id"] != session_id]

    def logout_all(self, sub: str) -> None:
        self._ensure(sub)
        self.sessions[sub] = []

    def list_credentials(self, sub: str) -> list[dict[str, Any]]:
        self._ensure(sub)
        return [dict(c) for c in self.credentials[sub]]

    def list_events(self, date_from: str, first: int, max_results: int) -> list[dict[str, Any]]:
        rows = sorted(self.events, key=lambda e: e.get("time", 0), reverse=True)  # newest first, like Keycloak
        return [dict(e) for e in rows[first:first + max_results]]

    def delete_user(self, sub: str) -> None:
        self.sessions.pop(sub, None)
        self.credentials.pop(sub, None)
        self.deleted.add(sub)
        self.roles.pop(sub, None)

    def has_realm_role(self, sub: str, role: str) -> bool:
        return role in self.roles.get(sub, set())

    def set_realm_role(self, sub: str, role: str, on: bool) -> bool:
        if sub in self.deleted:
            return False
        have = self.roles.setdefault(sub, set())
        if on == (role in have):
            return False
        (have.add if on else have.discard)(role)
        return True


_admin: KeycloakAdminLike | None = None


def set_admin(admin: KeycloakAdminLike | None) -> None:
    """Tests: use `admin`; None goes back to the env-selected client."""
    global _admin
    _admin = admin


def is_configured() -> bool:
    return bool(os.environ.get("AGORA_KEYCLOAK_ADMIN_URL"))


def get_admin() -> KeycloakAdminLike:
    global _admin
    if _admin is None:
        url = os.environ.get("AGORA_KEYCLOAK_ADMIN_URL", "")
        if url:
            _admin = KeycloakAdmin(url, os.environ.get("AGORA_KEYCLOAK_ADMIN_REALM", "agora"),
                                   os.environ.get("AGORA_KEYCLOAK_ADMIN_CLIENT_ID", "agora-security"),
                                   os.environ.get("AGORA_KEYCLOAK_ADMIN_CLIENT_SECRET", ""),
                                   token_realm=os.environ.get("AGORA_KEYCLOAK_ADMIN_TOKEN_REALM", ""))
        else:
            _admin = FakeKeycloakAdmin()
    return _admin
