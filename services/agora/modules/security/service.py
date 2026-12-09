"""Account security: credential status, signed-in devices, setup links, sign-in alerts, checkup."""
from __future__ import annotations

import hashlib
import hmac
import os
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.config import get_settings
from agora.core.errors import BadRequest, NotFound
from agora.core.ids import utcnow
from agora.core.models import User
from agora.core.notify import notify

from . import keycloak
from .models import LoginFingerprint

FINGERPRINT_DAYS = 180
SECURITY_LINK = "/settings#security"
LOW_RECOVERY_CODES = 3
MANY_SESSIONS = 5
# Keycloak application-initiated actions (kc_action) per setup method.
SETUP_ACTIONS = {"totp": "CONFIGURE_TOTP", "passkey": "webauthn-register-passwordless",
                 "recovery-codes": "CONFIGURE_RECOVERY_AUTHN_CODES", "password": "UPDATE_PASSWORD"}
CLIENT_LABELS = {"agora-web": "Agora on the web", "agora-mobile": "Agora app", "agora-admin": "Staff console",
                 "zulip": "Chat", "mastodon": "Feed"}
CREDENTIAL_EVENTS = {"UPDATE_PASSWORD", "UPDATE_TOTP", "REMOVE_TOTP", "UPDATE_CREDENTIAL", "REMOVE_CREDENTIAL",
                     "RESET_PASSWORD"}
CREDENTIAL_WORDS = {"password": "password", "otp": "authenticator app", "webauthn": "security key",
                    "webauthn-passwordless": "passkey", "recovery-authn-codes": "recovery codes"}

events.register_persisted_fields("security.session_ended", ("user_id", "scope"))
events.register_persisted_fields("security.new_login", ("user_id",))


# ---- helpers -----------------------------------------------------------------------------------------------------
def _sub(db: Session, user_id: str) -> str | None:
    user = db.get(User, user_id)
    if user is None:
        raise NotFound("user not found")
    if user.keycloak_sub:
        return user.keycloak_sub
    # Dev users (dev tokens) have no Keycloak id; the fake still gives them a realistic state.
    return None if keycloak.is_configured() else user.id


def _iso_ms(ms: Any) -> str | None:
    if not isinstance(ms, int | float):
        return None
    if ms < 10_000_000_000:  # Keycloak sessions report seconds in some versions, milliseconds in others
        ms = ms * 1000
    return datetime.fromtimestamp(ms / 1000, tz=UTC).isoformat()


def _key(purpose: str) -> bytes:
    s = get_settings()
    return hashlib.sha256(f"agora-security-{purpose}:{s.secrets_key or s.internal_webhook_secret}".encode()).digest()


def _aware(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=UTC)


# ---- credentials, sessions, overview ------------------------------------------------------------------------------
def credentials_status(db: Session, user_id: str) -> dict[str, Any]:
    sub = _sub(db, user_id)
    creds = keycloak.get_admin().list_credentials(sub) if sub else []
    by_type: dict[str, list[dict[str, Any]]] = {}
    for c in creds:
        by_type.setdefault(c["type"], []).append(c)
    rec = by_type.get("recovery-authn-codes", [])
    pw = by_type.get("password", [])
    return {
        "password": bool(pw), "password_set_at": _iso_ms(pw[0].get("created")) if pw else None,
        "authenticator_app": bool(by_type.get("otp")),
        "security_keys": len(by_type.get("webauthn", [])),
        "passkeys": len(by_type.get("webauthn-passwordless", [])),
        "recovery_codes": bool(rec), "recovery_codes_left": rec[0].get("remaining") if rec else None,
    }


def _device_label(clients: list[str]) -> str:
    names = [CLIENT_LABELS.get(c, "") for c in clients]
    names = list(dict.fromkeys(n for n in names if n))
    return " · ".join(names) if names else "Signed-in device"


def list_sessions(db: Session, user_id: str, current_sid: str | None = None) -> list[dict[str, Any]]:
    """Signed-in sessions, newest activity first. Never includes IP addresses."""
    sub = _sub(db, user_id)
    raw = keycloak.get_admin().list_sessions(sub) if sub else []
    out = [{"id": s["id"], "device": _device_label(s.get("clients") or []), "started_at": _iso_ms(s.get("start")),
            "last_active_at": _iso_ms(s.get("last_access")), "current": bool(current_sid) and s["id"] == current_sid}
           for s in raw]
    return sorted(out, key=lambda s: s["last_active_at"] or "", reverse=True)


def end_session(db: Session, user_id: str, session_id: str) -> None:
    """Sign one of the member's own sessions out. A session id that is not theirs is a 404 (no probing)."""
    sub = _sub(db, user_id)
    admin = keycloak.get_admin()
    if not sub or session_id not in {s["id"] for s in admin.list_sessions(sub)}:
        raise NotFound("session not found")
    admin.delete_session(session_id)
    events.publish(db, "security.session_ended", {"user_id": user_id, "scope": "one"})


def sign_out_everywhere(db: Session, user_id: str) -> dict[str, Any]:
    """Third-pass audit N6: Keycloak sessions AND every other credential (signout.py)."""
    from . import signout

    return signout.sign_out_everywhere(db, user_id, _sub(db, user_id))


def checkup(creds: dict[str, Any], session_count: int, alerts: bool = False) -> list[dict[str, Any]]:
    left = creds.get("recovery_codes_left")
    low = creds["recovery_codes"] and isinstance(left, int) and left <= LOW_RECOVERY_CODES
    two_step = creds["authenticator_app"] or creds["security_keys"] > 0
    items = [
        {"key": "two_factor", "done": two_step, "title": "Turn on two-step sign-in with an authenticator app",
         "action": "totp"},
        {"key": "recovery_codes", "done": creds["recovery_codes"] and not low,
         "title": (f"Only {left} recovery codes left: make a new set" if low else "Save your recovery codes somewhere safe"),
         "action": "recovery-codes"},
        {"key": "passkey", "done": creds["passkeys"] > 0, "title": "Add a passkey for faster, phishing-proof sign-in",
         "action": "passkey"},
        {"key": "sessions", "done": session_count <= MANY_SESSIONS, "title": "Review your signed-in devices",
         "action": "sessions"},
        # Truthful (audit N16): "on" only while Keycloak's events actually reach Agora (eventfeed.py).
        {"key": "login_alerts", "done": alerts,
         "title": "Sign-in alerts are on" if alerts else "Sign-in alerts are not available right now", "action": None},
    ]
    if creds["password"]:
        items.insert(0, {"key": "password", "done": True, "title": "Your password is set", "action": "password"})
    return items


def overview(db: Session, user_id: str, current_sid: str | None = None) -> dict[str, Any]:
    creds = credentials_status(db, user_id)
    sessions = list_sessions(db, user_id, current_sid)
    from .eventfeed import alerts_active

    alerts = alerts_active(db)
    return {**creds, "two_factor": creds["authenticator_app"] or creds["security_keys"] > 0,
            "sessions_count": len(sessions), "login_alerts": alerts, "checkup": checkup(creds, len(sessions), alerts)}


def setup_url(method: str) -> dict[str, Any]:
    """Sign-in URL that runs Keycloak's application-initiated action for `method`, back to the web app."""
    action = SETUP_ACTIONS.get(method)
    if action is None:
        raise BadRequest("unknown method")
    from agora.core.meetings import web_url

    client_id = os.environ.get("AGORA_SECURITY_WEB_CLIENT_ID", "agora-web")
    q = {"client_id": client_id, "response_type": "code", "scope": "openid", "kc_action": action,
         "redirect_uri": f"{web_url()}/auth/callback"}
    return {"method": method, "action": action,
            "url": f"{get_settings().oidc_issuer.rstrip('/')}/protocol/openid-connect/auth?{urlencode(q)}"}


# ---- sign-in alerts ------------------------------------------------------------------------------------------------
def _label(browser: str, os_name: str) -> str:
    if browser and os_name:
        return f"{browser} on {os_name}"
    return browser or os_name or "an unrecognised browser"


def record_login(db: Session, payload: dict[str, Any], now: datetime | None = None) -> bool:
    """Remember the coarse sign-in fingerprint; True (and a notification) when it is new for a member who already
    had at least one. A member's very first sign-in is not alerted."""
    user_id = str(payload.get("user_id") or "")
    if not user_id:
        return False
    now = now or utcnow()
    browser, os_name = str(payload.get("browser") or "")[:40], str(payload.get("os") or "")[:40]
    raw = f"{browser}|{os_name}|{payload.get('ip_prefix_hash') or ''}"
    fp = hmac.new(_key("fp"), raw.encode(), hashlib.sha256).hexdigest()[:64]
    row = db.execute(select(LoginFingerprint).where(LoginFingerprint.user_id == user_id,
                                                    LoginFingerprint.fingerprint == fp)).scalar_one_or_none()
    if row is not None:
        row.last_seen, row.seen_count = now, (row.seen_count or 0) + 1
        db.flush()
        return False
    had_any = db.execute(select(LoginFingerprint.id).where(LoginFingerprint.user_id == user_id).limit(1)).first()
    label = _label(browser, os_name)
    db.add(LoginFingerprint(user_id=user_id, fingerprint=fp, label=label[:80], first_seen=now, last_seen=now))
    db.flush()
    if not had_any:
        return False
    notify(db, user_id, "security.new_login", "New sign-in to your account",
           f"Someone signed in to your Agora account from {label}. If this was you, there is nothing to do. "
           "If it wasn't you, change your password and choose \"Sign out everywhere\" in Settings, Security.",
           {"link": SECURITY_LINK, "device": label})
    events.publish(db, "security.new_login", {"user_id": user_id})
    return True


def credential_changed(db: Session, payload: dict[str, Any]) -> None:
    user_id = str(payload.get("user_id") or "")
    etype = str(payload.get("type") or "").upper()
    if not user_id or etype not in CREDENTIAL_EVENTS:
        return
    ctype = str(payload.get("credential_type") or "")
    if etype in ("UPDATE_PASSWORD", "RESET_PASSWORD"):
        thing, verb = "password", "changed"
    elif etype in ("UPDATE_TOTP", "REMOVE_TOTP"):
        thing, verb = "authenticator app", "removed" if etype == "REMOVE_TOTP" else "set up"
    else:
        thing = CREDENTIAL_WORDS.get(ctype, "sign-in method")
        verb = "removed" if etype == "REMOVE_CREDENTIAL" else "updated"
    notify(db, user_id, "security.credential_changed", f"Your {thing} was {verb}",
           f"Your Agora {thing} was {verb}. If this wasn't you, reset your password and choose "
           "\"Sign out everywhere\" in Settings, Security.", {"link": SECURITY_LINK})


def prune_fingerprints(db: Session, now: datetime | None = None) -> int:
    cutoff = (now or utcnow()) - timedelta(days=FINGERPRINT_DAYS)
    n = db.execute(delete(LoginFingerprint).where(LoginFingerprint.last_seen < cutoff)
                   .execution_options(synchronize_session=False)).rowcount or 0
    db.flush()
    return n


def known_devices(db: Session, user_id: str) -> list[dict[str, Any]]:
    rows = db.execute(select(LoginFingerprint).where(LoginFingerprint.user_id == user_id)
                      .order_by(LoginFingerprint.last_seen.desc())).scalars()
    return [{"device": r.label, "first_seen": _aware(r.first_seen).isoformat(), "last_seen": _aware(r.last_seen).isoformat()}
            for r in rows]


def delete_user_data(db: Session, user_id: str) -> None:
    db.execute(delete(LoginFingerprint).where(LoginFingerprint.user_id == user_id)
               .execution_options(synchronize_session=False))
    db.flush()
