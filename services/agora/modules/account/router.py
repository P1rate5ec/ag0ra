from __future__ import annotations

import hmac
import json
from datetime import date
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.auth import (
    Principal,
    first_seen_user,
    get_principal,
    require_admin,
    require_human,
    require_moderator,
    require_recent_auth,
)
from agora.core.config import get_settings
from agora.core.db import get_db
from agora.core.errors import BadRequest, NotFound
from agora.core.models import User
from agora.modules.staffaudit import api as staffaudit
from agora.modules.tripwire.api import exports_open

from . import agegate, erasure, feedlink, lifecycle, remote, service, webhook
from . import export as bundle
from .admin_routes import register as register_admin_routes
from .privacy_routes import register as register_privacy_routes

router = APIRouter(prefix="/account", tags=["account"])
DB = Depends(get_db)
PRINCIPAL = Depends(get_principal)
HUMAN = Depends(require_human)
MOD = Depends(require_moderator)
ADMIN = Depends(require_admin)


class ConfirmAdult(BaseModel):
    confirm: bool


class BanBody(BaseModel):
    reason: str = ""


async def _raw_body(request: Request) -> bytes:
    return await request.body()


@router.post("/keycloak/events")
def keycloak_events(request: Request, raw: bytes = Depends(_raw_body), db: Session = DB) -> dict[str, Any]:
    """Keycloak event listener webhook (audit M14): HMAC-signed with AGORA_KEYCLOAK_WEBHOOK_SECRET (webhook.py).
    Handles user events (REGISTER, DELETE_ACCOUNT) and admin events (USER DELETE)."""
    try:
        webhook.verify(raw, request.headers.get(webhook.TS_HEADER), request.headers.get(webhook.SIG_HEADER),
                       request.client.host if request.client else None)
        webhook.remember(db, request.headers.get(webhook.TS_HEADER), request.headers.get(webhook.SIG_HEADER))
    except webhook.WebhookAuthError as exc:
        raise HTTPException(exc.status, exc.detail) from exc
    try:
        body = json.loads(raw or b"{}")
    except ValueError as exc:
        raise BadRequest("body must be JSON") from exc
    if not isinstance(body, dict):
        raise BadRequest("body must be a JSON object")
    try:  # a verified call: the webhook feed of sign-in alerts works (audit N16)
        from agora.modules.security import api as security

        security.mark_webhook_ok(db)
    except ImportError:
        pass
    return handle_keycloak_event(db, body)


def handle_keycloak_event(db: Session, body: dict[str, Any]) -> dict[str, Any]:
    etype = str(body.get("type", "")).upper()
    details = body.get("details") or {}
    sub = body.get("userId")
    if not sub and body.get("resourceType") == "USER":  # admin event: resourcePath "users/<id>"
        sub = str(body.get("resourcePath", "")).removeprefix("users/") or None
        etype = "DELETE_ACCOUNT" if str(body.get("operationType", "")).upper() == "DELETE" else etype
    if not sub:
        raise BadRequest("userId missing")
    user = db.execute(select(User).where(User.keycloak_sub == sub)).scalar_one_or_none()
    if etype == "REGISTER":
        if user is None:
            # The member's first API calls can race this webhook: first_seen_user re-reads the winner's row
            # instead of failing on the unique keycloak_sub (review 736d350 #1).
            user = first_seen_user(db, {"sub": sub, "email": details.get("email"),
                                        "preferred_username": details.get("username") or details.get("first_name") or ""})
        else:
            service.enqueue_provisioning(db, user.id)  # idempotent, after commit
        return {"ok": True, "user_id": user.id}
    if etype in ("DELETE_ACCOUNT", "DELETE"):
        er = erasure.start(db, user.id, source="keycloak") if user is not None else None
        out: dict[str, Any] = {"ok": True, "started": er is not None}
        if er is not None:
            out.update(erasure_id=er.id, erasure_status=er.status)
        return out
    if user is not None:  # other user events (LOGIN, credential changes): the security module's login alerts
        events.publish(db, "account.keycloak_event", _coarse_event(body, etype, user.id))
    return {"ok": True, "ignored": etype}


def _coarse_event(body: dict[str, Any], etype: str, user_id: str) -> dict[str, Any]:
    """Least-data form of a Keycloak event: never the raw IP or the full user agent (security module README)."""
    import hashlib
    import ipaddress
    import re

    details = body.get("details") or {}
    ua = str(details.get("user_agent") or details.get("userAgent") or body.get("userAgent") or "")[:512]
    browser = next((n for n, rx in (("Edge", r"Edg/"), ("Opera", r"OPR/"), ("Firefox", r"Firefox/"),
                                    ("Chrome", r"Chrome/|CriOS/"), ("Safari", r"Safari/")) if re.search(rx, ua)), "")
    os_name = next((n for n, rx in (("Android", r"Android"), ("iOS", r"iPhone|iPad"), ("Windows", r"Windows"),
                                    ("macOS", r"Mac OS X|Macintosh"), ("Linux", r"Linux")) if re.search(rx, ua)), "")
    prefix_hash = ""
    try:
        addr = ipaddress.ip_address(str(body.get("ipAddress") or details.get("ip_address") or ""))
        net = ipaddress.ip_network(f"{addr}/{24 if addr.version == 4 else 48}", strict=False)
        s = get_settings()
        key = hashlib.sha256(("agora-account-ip:" + (s.secrets_key or s.internal_webhook_secret)).encode()).digest()
        prefix_hash = hmac.new(key, str(net).encode(), hashlib.sha256).hexdigest()[:32]
    except ValueError:
        pass
    ctype = str(details.get("credential_type") or "")[:40]
    return {"user_id": user_id, "type": etype, "time": body.get("time") if isinstance(body.get("time"), int) else None,
            "client_id": str(body.get("clientId") or "")[:64], "browser": browser, "os": os_name,
            "ip_prefix_hash": prefix_hash, "credential_type": ctype}


@router.get("/me")
def me(p: Principal = PRINCIPAL, db: Session = DB) -> dict[str, Any]:
    user = db.get(User, p.user_id)
    if user is None:
        raise NotFound()
    prov = service.get_provisioning(db, user.id)
    out = service.user_summary(user)
    out["provisioning"] = {"zulip": prov.zulip_status, "mastodon": prov.mastodon_status}
    out.update(lifecycle.state(db, user.id))  # deactivated_at, deletion_scheduled_at
    return out


class ConfirmAge(BaseModel):
    birth_date: date  # used once to work out the two flags below, then dropped: never stored or logged


def _age_call(fn: Any, *args: Any) -> dict[str, Any] | JSONResponse:
    """Refusals are ANSWERED, not raised, so the under-13 marker written before the refusal is committed."""
    try:
        return fn(*args)
    except agegate.AgeCheckError as exc:
        return JSONResponse({"detail": exc.detail}, status_code=exc.status)


@router.post("/confirm-age", response_model=None)
def confirm_age(body: ConfirmAge, p: Principal = HUMAN, db: Session = DB) -> dict[str, Any] | JSONResponse:
    """One-time age check at sign-up (agegate.py). Only the outcome is kept (age_checked, adult_confirmed), never
    the date. Write-once: the same outcome again is answered as before; a different one is 409. Under 13: refused
    with a neutral message, and a hashed marker blocks an immediate retry."""
    user = db.get(User, p.user_id)
    if user is None:
        raise NotFound()
    return _age_call(agegate.confirm_age, db, user, body.birth_date)


@router.post("/confirm-adult", response_model=None)
def confirm_adult(body: ConfirmAdult, p: Principal = HUMAN, db: Session = DB) -> dict[str, Any] | JSONResponse:
    """Older clients. Reports the status derived from the birth-date check; never upgrades on a bare claim
    (409 when the age check is not done yet; use /confirm-age)."""
    if not body.confirm:
        raise BadRequest("confirm is required")
    user = db.get(User, p.user_id)
    if user is None:
        raise NotFound()
    return _age_call(agegate.confirm_adult_legacy, user)


@router.post("/export", response_model=None, dependencies=[Depends(exports_open)])  # audit N15 kill switch
def export(format: str = "json", p: Principal = HUMAN, db: Session = DB) -> dict[str, Any] | Response:
    """Everything Agora holds about the member, plus chat messages and feed posts where available, and a manifest.
    `?format=zip` returns the same as a zip (README.txt, manifest.json, account.json, modules/, chat/, feed/)."""
    require_recent_auth(p, "download all your data")  # audit N16: a stolen short-lived token is not enough
    data = bundle.build(db, p.user_id)
    if format == "zip":
        return Response(bundle.to_zip(data), media_type="application/zip",
                        headers={"Content-Disposition": 'attachment; filename="agora-export.zip"'})
    return data


@router.delete("/me")
def delete_me(now: bool = False, p: Principal = HUMAN, db: Session = DB) -> dict[str, Any]:
    """Schedules deletion 30 days out (account deactivated meanwhile; cancel with POST /me/cancel-deletion).
    `?now=true` deletes at once (the web asks the member to type DELETE first)."""
    if now:
        require_recent_auth(p, "delete your account at once")  # audit N16 (the 30-day schedule stays reversible)
        er = erasure.start(db, p.user_id, source="member")
        if er is None:
            raise NotFound("account not found")
        # "deleted" turns true only when every step is done; follow the receipt at GET /account/erasures/{id}.
        return {**erasure.describe(db, er), "scheduled": False}
    return lifecycle.schedule_deletion(db, p.user_id)


def _two_person(db: Session, p: Principal, user_id: str, action: str, reason: str) -> dict[str, Any]:
    """Review (safety) #3: the direct routes follow the moderation two-person rule (moderation/staff_actions.py).
    Fails closed (503) when the moderation module is unavailable."""
    try:
        from agora.modules.moderation.api import staff_action
    except ImportError as exc:  # pragma: no cover - moderation is a core module
        raise HTTPException(503, "moderation is unavailable") from exc
    return staff_action(db, p.user_id, p.is_admin, user_id, action, reason)


@router.post("/admin/users/{user_id}/ban")
def ban_user(user_id: str, body: BanBody, p: Principal = MOD, db: Session = DB) -> dict[str, Any]:
    """Two staff members: the first call proposes (status "awaiting_second", nothing changes yet), a call by a
    different staff member applies the ban. Only an admin may ban an admin."""
    if user_id == p.user_id:
        raise BadRequest("cannot ban yourself")
    out = _two_person(db, p, user_id, "ban", body.reason)
    if out["state"] == "proposed":
        staffaudit.record(db, p, "account.ban_proposed", [user_id], ("user", user_id), body.reason)
        return {"user_id": user_id, "status": "awaiting_second", "report_id": out["report_id"]}
    staffaudit.record(db, p, "account.ban", [user_id], ("user", user_id), body.reason)
    # Engines are updated after commit and retried; "engines" says whether they caught up (audit C6).
    return {"user_id": user_id, "status": "banned", "report_id": out["report_id"], "engines": remote.status(db, user_id)}


@router.post("/admin/users/{user_id}/unban")
def unban_user(user_id: str, body: BanBody | None = None, p: Principal = MOD, db: Session = DB) -> dict[str, Any]:
    """Two staff members, like a ban: first call proposes, a different staff member's call lifts it."""
    reason = body.reason if body else ""
    out = _two_person(db, p, user_id, "unban", reason)
    if out["state"] == "proposed":
        staffaudit.record(db, p, "account.unban_proposed", [user_id], ("user", user_id), reason)
        return {"user_id": user_id, "status": "awaiting_second", "report_id": out["report_id"]}
    staffaudit.record(db, p, "account.unban", [user_id], ("user", user_id), reason)
    return {"user_id": user_id, "status": "active", "report_id": out["report_id"], "engines": remote.status(db, user_id)}


@router.post("/admin/provisioning/retry")
def retry(_: Principal = ADMIN, db: Session = DB) -> dict[str, int]:
    return {"retried": service.retry_failed(db)}


# ---- feed engine link (LIVE-002): the member's feed account is made by the engine at their first SSO sign-in;
# these routes get Agora a token for it through the engine's OAuth consent.
@router.get("/feed/link")
def feed_link_status(p: Principal = PRINCIPAL, db: Session = DB) -> dict[str, Any]:
    return feedlink.link_status(db, p.user_id)


@router.post("/feed/link")
def feed_link_start(p: Principal = HUMAN, db: Session = DB) -> dict[str, Any]:
    """Returns {authorize_url, expires_in}: open authorize_url in the member's browser."""
    try:
        return feedlink.start_link(db, p.user_id)
    except feedlink.LinkError as exc:
        raise HTTPException(exc.status, exc.reason) from exc


@router.get("/feed/callback", response_model=None)
def feed_link_callback(state: str = "", code: str | None = None, error: str | None = None,
                       db: Session = DB) -> JSONResponse | RedirectResponse:
    """The engine redirects the browser here. No bearer token: the single-use, short-lived state names the user.
    Errors are answered (not raised) so the used state is still committed."""
    done = get_settings().feed_link_done_url
    try:
        out = feedlink.finish_link(db, state, code, error)
    except feedlink.LinkError as exc:
        if done:
            return RedirectResponse(f"{done}?{urlencode({'feed': 'error', 'reason': exc.reason})}", status_code=303)
        return JSONResponse({"linked": False, "reason": exc.reason}, status_code=exc.status)
    if done:
        return RedirectResponse(f"{done}?feed=linked", status_code=303)
    return JSONResponse(out)


register_privacy_routes(router)  # /privacy, /deactivate, /reactivate, /me/cancel-deletion
register_admin_routes(router)  # /erasures/{id}, /admin/erasures, /admin/users/{id}/age-check/reset
