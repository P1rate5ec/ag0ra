"""Routes under /v1/notifications."""
from __future__ import annotations

import base64
import hmac
import json
import os
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal
from agora.core.db import get_db
from agora.core.ids import utcnow
from agora.core.models import User

from . import mail, providers, service, webpush
from .models import NotificationItem

router = APIRouter(prefix="/notifications", tags=["notifications"])
CURRENT = Depends(get_principal)
DB = Depends(get_db)
LIMIT = Query(30, ge=1, le=100)
TOKEN_Q = Query(min_length=1)
ENDPOINT_Q = Query(min_length=8, max_length=2048)
UNSUB_Q = Query(min_length=3, max_length=300)


def _item(i: NotificationItem) -> dict:
    return {"id": i.id, "kind": i.kind, "title": i.title, "body": i.body, "data": i.data, "source": i.source,
            "read": i.read_at is not None, "read_at": i.read_at.isoformat() if i.read_at else None,
            "created_at": i.created_at.isoformat()}


def _prefs(p) -> dict:
    until = service.paused_until(p, utcnow())
    forever = bool(until and until >= service.PAUSED_FOREVER)
    return {"kinds": p.kinds or {}, "defaults": service.DEFAULT_FLAGS, "quiet_start": p.quiet_start,
            "quiet_end": p.quiet_end, "timezone": p.timezone, "push_include_body": p.push_include_body,
            "paused_until": None if until is None or forever else until.isoformat(), "paused_indefinitely": forever,
            "email_include_body": bool(p.email_include_body), "email_opt_out": bool(p.email_opt_out)}


@router.get("")
def list_notifications(unread_only: bool = False, limit: int = LIMIT, before: str | None = None,
                       cursor: str | None = None, p: Principal = CURRENT, db: Session = DB):
    """Newest first. Page with `cursor` = the previous page's `next_cursor`. `next_before` carries the same opaque
    cursor and is accepted back as `before` (older clients); a bare ISO timestamp in `before` still works too."""
    items = service.list_items(db, p.user_id, unread_only=unread_only, limit=limit, cursor=cursor or before)
    nxt = service.encode_cursor(items[-1]) if len(items) == limit else None
    return {"items": [_item(i) for i in items], "unread_count": service.unread_count(db, p.user_id),
            "next_cursor": nxt, "next_before": nxt}


@router.get("/unread-count")
def unread(p: Principal = CURRENT, db: Session = DB):
    return {"unread_count": service.unread_count(db, p.user_id)}


@router.post("/read-all")
def read_all(p: Principal = CURRENT, db: Session = DB):
    return {"marked": service.mark_all_read(db, p.user_id), "unread_count": 0}


class PrefsIn(BaseModel):
    kinds: dict[str, dict[str, bool]] | None = None
    quiet_start: str | None = None
    quiet_end: str | None = None
    clear_quiet: bool = False
    timezone: str | None = None
    push_include_body: bool | None = None
    email_include_body: bool | None = None
    email_opt_out: bool | None = None


@router.get("/preferences")
def get_preferences(p: Principal = CURRENT, db: Session = DB):
    return _prefs(service.get_prefs(db, p.user_id))


@router.put("/preferences")
def put_preferences(body: PrefsIn, p: Principal = CURRENT, db: Session = DB):
    return _prefs(service.update_prefs(db, p.user_id, kinds=body.kinds, quiet_start=body.quiet_start,
                                       quiet_end=body.quiet_end, timezone_name=body.timezone,
                                       push_include_body=body.push_include_body, clear_quiet=body.clear_quiet,
                                       email_include_body=body.email_include_body, email_opt_out=body.email_opt_out))


class PauseIn(BaseModel):
    duration: str = Field(description="1h | 8h | 24h | forever | off")


@router.post("/pause")
def pause(body: PauseIn, p: Principal = CURRENT, db: Session = DB):
    """Pause all notifications (push and e-mail digest; in-app items still collect). Security notices still arrive."""
    return _prefs(service.set_pause(db, p.user_id, body.duration))


@router.delete("/pause")
def resume(p: Principal = CURRENT, db: Session = DB):
    return _prefs(service.set_pause(db, p.user_id, None))


@router.get("/controls")
def controls(p: Principal = CURRENT, db: Session = DB):
    """Everything the notification controls card shows: pause, quiet hours, e-mail in use, browser push."""
    prefs = service.get_prefs(db, p.user_id)
    user = db.get(User, p.user_id)
    digest_kinds = sorted(k for k, f in (prefs.kinds or {}).items() if isinstance(f, dict) and f.get("email_digest"))
    web = [d for d in service.devices_of(db, p.user_id) if d.platform == "web"]
    return {**_prefs(prefs),
            "email": {"address": user.email if user else None, "digest_kinds": digest_kinds,
                      "digest_on": bool(digest_kinds) and not prefs.email_opt_out, "opted_out": bool(prefs.email_opt_out)},
            "webpush": {"configured": bool(webpush.configured_public_key()), "subscriptions": len(web)}}


@router.post("/test")
def test_notification(p: Principal = CURRENT, db: Session = DB):
    return service.send_test(db, p.user_id)


# ---- browser (web) push --------------------------------------------------------------------------

@router.get("/webpush/public-key")
def webpush_public_key():
    key = webpush.configured_public_key()
    return {"public_key": key or None, "configured": bool(key)}


class WebPushKeys(BaseModel):
    p256dh: str = Field(max_length=200)
    auth: str = Field(max_length=100)


class WebPushIn(BaseModel):
    endpoint: str = Field(min_length=8, max_length=2048)
    keys: WebPushKeys
    app_version: str = ""


@router.post("/webpush/subscriptions", status_code=201)
def webpush_subscribe(body: WebPushIn, p: Principal = CURRENT, db: Session = DB):
    token = json.dumps({"endpoint": body.endpoint, "keys": body.keys.model_dump()})
    d = service.register_device(db, p.user_id, "web", token, body.app_version or "web")
    return {"id": d.id, "platform": "web"}


@router.delete("/webpush/subscriptions")
def webpush_unsubscribe(endpoint: str = ENDPOINT_Q, p: Principal = CURRENT, db: Session = DB):
    return {"removed": service.remove_web_subscription(db, p.user_id, endpoint)}


# ---- one-click e-mail unsubscribe (no sign-in: the signed token names the member) ----------------

def _unsubscribe(token: str, db: Session) -> PlainTextResponse:
    user_id = mail.user_from_token(token)
    if user_id is None or db.get(User, user_id) is None:
        return PlainTextResponse("This unsubscribe link is not valid. You can change e-mail settings in Agora under "
                                 "Settings > Notifications.", status_code=400)
    service.unsubscribe(db, user_id)
    return PlainTextResponse("You are unsubscribed from Agora e-mail digests. Security notices about your own account "
                             "are still sent. You can turn digests back on in Settings > Notifications.")


@router.get("/unsubscribe", response_class=PlainTextResponse)
def unsubscribe_get(token: str = UNSUB_Q, db: Session = DB):
    return _unsubscribe(token, db)


@router.post("/unsubscribe", response_class=PlainTextResponse)
def unsubscribe_post(token: str = UNSUB_Q, db: Session = DB):
    """RFC 8058 one-click (mail clients POST "List-Unsubscribe=One-Click")."""
    return _unsubscribe(token, db)


class DeviceIn(BaseModel):
    platform: str
    token: str = Field(min_length=1, max_length=4096)
    app_version: str = ""


@router.post("/devices", status_code=201)
def add_device(body: DeviceIn, p: Principal = CURRENT, db: Session = DB):
    d = service.register_device(db, p.user_id, body.platform, body.token, body.app_version)
    return {"id": d.id, "platform": d.platform, "app_version": d.app_version}


@router.delete("/devices")
def delete_device(token: str = TOKEN_Q, p: Principal = CURRENT,
                  db: Session = DB):
    return {"removed": service.remove_device(db, p.user_id, token)}


@router.post("/{item_id}/read")
def read_one(item_id: str, p: Principal = CURRENT, db: Session = DB):
    return _item(service.mark_read(db, p.user_id, item_id))


# ---- Zulip push bouncer compatibility (shape partly UNVERIFIED, see README) -------------------

def _relay_secret_ok(authorization: str | None, x_secret: str | None) -> bool:
    secret = os.environ.get("AGORA_ZULIP_RELAY_SECRET", "")
    if not secret:
        raise HTTPException(503, "zulip relay is not configured")
    supplied = [x_secret or ""]
    if authorization and authorization.lower().startswith("basic "):
        try:  # Zulip servers authenticate to a bouncer with HTTP basic auth "<server uuid>:<api key>"
            supplied.append(base64.b64decode(authorization[6:]).decode().split(":", 1)[-1])
        except ValueError:
            return False
    return any(hmac.compare_digest(s.encode(), secret.encode()) for s in supplied if s)


@router.post("/relay/zulip")
def relay_zulip(payload: dict[str, Any], authorization: str | None = Header(default=None),
                x_agora_relay_secret: str | None = Header(default=None), db: Session = Depends(get_db)):
    """Receives what a self-hosted Zulip server forwards to its push bouncer and delivers it to the tokens it lists.

    Expected body (unverified against a live server): {apple_devices: [token], android_devices: [token],
    apns_payload: {...}, gcm_payload: {...}, gcm_options: {...}}. Zulip applies the user's content-privacy
    setting before forwarding (content redacted in infra); Apple alert text (stream, topic, sender) is replaced by a
    generic line unless the device's member turned previews on (`service.relay_payload`, audit N12).
    """
    if not _relay_secret_ok(authorization, x_agora_relay_secret):
        raise HTTPException(401, "bad relay secret")
    counts = {"apple": 0, "android": 0}
    deleted: dict[str, list[str]] = {"apple_devices": [], "android_devices": []}
    for key, platform, raw_key, label in (("apple_devices", "ios", "apns_payload", "apple"),
                                          ("android_devices", "android", "gcm_payload", "android")):
        raw = payload.get(raw_key)
        for token in (payload.get(key) or [])[:100]:
            if not isinstance(raw, dict) or not isinstance(token, str):
                continue
            out = service.relay_payload(db, platform, str(token), raw)  # audit N12: lock-screen text generic by default
            res = providers.provider_for(platform).send(str(token), providers.PushMessage(title="", raw=out))
            if res.status == providers.OK:
                counts[label] += 1
            elif res.status == providers.UNREGISTERED:
                deleted[key].append(token)
    return {"result": "success", "msg": "", "total_apple_devices": counts["apple"],
            "total_android_devices": counts["android"], "deleted_devices": deleted}
