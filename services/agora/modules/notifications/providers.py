"""Push providers behind an injectable HTTP transport. Nothing here touches the network in tests."""
from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import jwt

OK, UNREGISTERED, TRANSIENT, PERMANENT = "ok", "unregistered", "transient", "permanent"


@dataclass
class HttpRequest:
    method: str
    url: str
    headers: dict[str, str]
    body: bytes = b""


@dataclass
class HttpResponse:
    status: int
    body: bytes = b""

    def json(self) -> dict:
        try:
            out = json.loads(self.body or b"{}")
            return out if isinstance(out, dict) else {}
        except ValueError:
            return {}


Transport = Callable[[HttpRequest], HttpResponse]


def httpx_transport(http2: bool = False) -> Transport:
    """Real transport (used only when keys are configured). APNs needs http2 (`pip install httpx[http2]`)."""

    def send(req: HttpRequest) -> HttpResponse:
        import httpx

        with httpx.Client(http2=http2, timeout=10.0) as c:
            r = c.request(req.method, req.url, headers=req.headers, content=req.body)
            return HttpResponse(r.status_code, r.content)

    return send


@dataclass
class PushMessage:
    title: str
    body: str = ""  # empty unless the user opted in
    data: dict[str, str] = field(default_factory=dict)  # minimal: kind, item_id
    raw: dict | None = None  # pass-through payload (Zulip relay)
    # Idempotency key of this delivery (the outbox row id): a resend after a crash replaces the first copy on the
    # device instead of showing twice (APNs apns-collapse-id, FCM collapse_key + tag, Web Push Topic).
    collapse_id: str = ""


@dataclass
class SendResult:
    status: str
    detail: str = ""


class PushProvider:
    name = "base"

    def send(self, token: str, msg: PushMessage) -> SendResult:  # pragma: no cover - interface
        raise NotImplementedError


class FakeProvider(PushProvider):
    """Default when no keys are configured: records messages instead of sending them."""

    name = "fake"

    def __init__(self) -> None:
        self.sent: list[tuple[str, PushMessage]] = []
        self.responses: dict[str, str] = {}  # token -> status override (tests)

    def send(self, token: str, msg: PushMessage) -> SendResult:
        status = self.responses.get(token, OK)
        if status == OK:
            self.sent.append((token, msg))
        return SendResult(status, "fake")


class APNsProvider(PushProvider):
    """Apple Push Notification service over HTTP/2 with token (.p8, ES256 JWT) auth."""

    name = "apns"

    def __init__(self, key_pem: str, key_id: str, team_id: str, topic: str, transport: Transport,
                 sandbox: bool = False, clock: Callable[[], float] = time.time) -> None:
        self.key_pem, self.key_id, self.team_id, self.topic = key_pem, key_id, team_id, topic
        self.transport, self.clock = transport, clock
        self.host = "https://api.sandbox.push.apple.com" if sandbox else "https://api.push.apple.com"
        self._jwt: tuple[str, float] | None = None

    def provider_token(self) -> str:
        now = self.clock()
        if self._jwt is None or now - self._jwt[1] > 50 * 60:  # Apple: refresh between 20 and 60 minutes
            token = jwt.encode({"iss": self.team_id, "iat": int(now)}, self.key_pem, algorithm="ES256",
                               headers={"kid": self.key_id})
            self._jwt = (token, now)
        return self._jwt[0]

    def build_payload(self, msg: PushMessage) -> dict:
        if msg.raw is not None:
            return msg.raw
        alert: dict[str, str] = {"title": msg.title}
        if msg.body:
            alert["body"] = msg.body
        return {"aps": {"alert": alert, "sound": "default"}, **msg.data}

    def send(self, token: str, msg: PushMessage) -> SendResult:
        headers = {"authorization": f"bearer {self.provider_token()}", "apns-topic": self.topic,
                   "apns-push-type": "alert", "content-type": "application/json"}
        if msg.collapse_id:
            headers["apns-collapse-id"] = msg.collapse_id[:64]
        req = HttpRequest("POST", f"{self.host}/3/device/{token}", headers, json.dumps(self.build_payload(msg)).encode())
        try:
            resp = self.transport(req)
        except Exception as exc:  # noqa: BLE001
            return SendResult(TRANSIENT, f"transport: {type(exc).__name__}")
        reason = resp.json().get("reason", "")
        if resp.status == 200:
            return SendResult(OK)
        if resp.status == 410 or reason in ("BadDeviceToken", "Unregistered", "DeviceTokenNotForTopic"):
            return SendResult(UNREGISTERED, reason)
        if resp.status in (429, 500, 502, 503, 504) or reason == "ExpiredProviderToken":
            if reason == "ExpiredProviderToken":
                self._jwt = None
            return SendResult(TRANSIENT, reason or str(resp.status))
        return SendResult(PERMANENT, reason or str(resp.status))


class FCMProvider(PushProvider):
    """Firebase Cloud Messaging HTTP v1 with service-account OAuth (RS256 JWT bearer grant)."""

    name = "fcm"
    SCOPE = "https://www.googleapis.com/auth/firebase.messaging"

    def __init__(self, service_account: dict, transport: Transport, clock: Callable[[], float] = time.time) -> None:
        self.sa, self.transport, self.clock = service_account, transport, clock
        self._access: tuple[str, float] | None = None  # (token, expires_at)

    def _access_token(self) -> str:
        now = self.clock()
        if self._access and now < self._access[1] - 60:
            return self._access[0]
        uri = self.sa.get("token_uri", "https://oauth2.googleapis.com/token")
        assertion = jwt.encode({"iss": self.sa["client_email"], "scope": self.SCOPE, "aud": uri,
                                "iat": int(now), "exp": int(now) + 3600}, self.sa["private_key"], algorithm="RS256")
        body = ("grant_type=urn%3Aietf%3Aparams%3Aoauth%3Agrant-type%3Ajwt-bearer&assertion=" + assertion).encode()
        resp = self.transport(HttpRequest("POST", uri, {"content-type": "application/x-www-form-urlencoded"}, body))
        data = resp.json()
        if resp.status != 200 or "access_token" not in data:
            raise RuntimeError(f"fcm oauth failed: {resp.status}")
        self._access = (data["access_token"], now + int(data.get("expires_in", 3600)))
        return self._access[0]

    def build_message(self, token: str, msg: PushMessage) -> dict:
        if msg.raw is not None:
            return {"message": {"token": token, "data": {k: str(v) for k, v in msg.raw.items()},
                                "android": {"priority": "HIGH"}}}
        notif = {"title": msg.title, **({"body": msg.body} if msg.body else {})}
        out: dict = {"token": token, "notification": notif, "data": msg.data}
        if msg.collapse_id:
            out["android"] = {"collapse_key": msg.collapse_id[:64], "notification": {"tag": msg.collapse_id[:64]}}
        return {"message": out}

    def send(self, token: str, msg: PushMessage) -> SendResult:
        try:
            access = self._access_token()
            resp = self.transport(HttpRequest(
                "POST", f"https://fcm.googleapis.com/v1/projects/{self.sa['project_id']}/messages:send",
                {"authorization": f"Bearer {access}", "content-type": "application/json"},
                json.dumps(self.build_message(token, msg)).encode()))
        except Exception as exc:  # noqa: BLE001
            return SendResult(TRANSIENT, f"transport: {type(exc).__name__}")
        if resp.status == 200:
            return SendResult(OK)
        err = resp.json().get("error", {}) if resp.body else {}
        status = str(err.get("status", ""))
        if resp.status == 404 or status in ("UNREGISTERED", "NOT_FOUND"):
            return SendResult(UNREGISTERED, status)
        if resp.status == 401:
            self._access = None
            return SendResult(TRANSIENT, "auth")
        if resp.status in (429, 500, 502, 503, 504):
            return SendResult(TRANSIENT, status or str(resp.status))
        return SendResult(PERMANENT, status or str(resp.status))


_providers: dict[str, PushProvider] | None = None


def set_providers(providers: dict[str, PushProvider] | None) -> None:
    """Override providers by platform (tests). None resets to env-based defaults."""
    global _providers
    _providers = providers


def _from_env() -> dict[str, PushProvider]:
    from . import webpush

    fake = FakeProvider()
    web = webpush.from_env(httpx_transport)
    out: dict[str, PushProvider] = {"ios": fake, "android": fake, "web": web if web.key is not None else fake}
    key_path, key_id, team = (os.environ.get(k, "") for k in
                              ("AGORA_APNS_KEY_PATH", "AGORA_APNS_KEY_ID", "AGORA_APNS_TEAM_ID"))
    if key_path and key_id and team and os.path.exists(key_path):
        with open(key_path) as fh:
            out["ios"] = APNsProvider(fh.read(), key_id, team, os.environ.get("AGORA_APNS_TOPIC", "org.agora.app"),
                                      httpx_transport(http2=True), os.environ.get("AGORA_APNS_SANDBOX") == "1")
    sa_path = os.environ.get("AGORA_FCM_SERVICE_ACCOUNT", "")
    if sa_path and os.path.exists(sa_path):
        with open(sa_path) as fh:
            out["android"] = FCMProvider(json.load(fh), httpx_transport())
    return out


def get_providers() -> dict[str, PushProvider]:
    global _providers
    if _providers is None:
        _providers = _from_env()
    return _providers


def provider_for(platform: str) -> PushProvider:
    return get_providers().get(platform, get_providers()["web"])


def __getattr__(name: str):  # `providers.WebPushProvider` (lives in webpush.py, which imports this module)
    if name == "WebPushProvider":
        from .webpush import WebPushProvider

        return WebPushProvider
    raise AttributeError(name)
