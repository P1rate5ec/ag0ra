"""Linking a member's feed-engine account to Agora (LIVE-002, decided design).

The feed engine creates the member's account itself at their first sign-in through Keycloak. Agora then asks for a
per-user token through the engine's normal OAuth consent (authorization code + PKCE S256): `start_link` makes the
authorize URL with a single-use `state` bound to the user, and `finish_link` (the browser comes back with
code + state) exchanges the code, checks the account, and stores account id (on `User`) and token (bridge token
store, encrypted). The engine account's e-mail must equal the Agora account's e-mail (both come from Keycloak), so
a member cannot link someone else's account, nor be tricked into linking theirs to another member.
"""
from __future__ import annotations

import base64
import hashlib
import logging
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.bridge import get_social_bridge
from agora.core.config import get_settings
from agora.core.crypto import open_secret, seal_secret
from agora.core.ids import utcnow
from agora.core.models import User

from .models import AccountFeedLink
from .service import get_provisioning

log = logging.getLogger("agora.account.feedlink")
LINK_TTL = timedelta(minutes=10)
NOT_LINKED = "not_linked"


class LinkError(Exception):
    """A link could not be finished. `reason` is a short machine word, safe to show and to put in a URL."""

    def __init__(self, reason: str, status: int = 400):
        super().__init__(reason)
        self.reason = reason
        self.status = status


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)  # SQLite returns naive datetimes


def start_link(db: Session, user_id: str) -> dict[str, Any]:
    user = db.get(User, user_id)
    if user is None or user.is_agent or user.status in ("banned", "deleted"):
        raise LinkError("not_allowed", 403)
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(32)
    redirect_uri = get_settings().feed_oauth_redirect_uri
    social = get_social_bridge()
    url = social.authorize_url(state, challenge, redirect_uri)
    db.add(AccountFeedLink(state=state, user_id=user_id, code_verifier=seal_secret(verifier), expires_at=utcnow() + LINK_TTL))
    db.flush()
    _lift_minor_hold(user)
    return {"authorize_url": url, "expires_in": int(LINK_TTL.total_seconds())}


def _lift_minor_hold(user: User) -> None:
    """A younger member's unlinked feed account is kept suspended (membership.py section 4) and a suspended account
    cannot give consent: lift the hold now, for this member's own account (exact e-mail) only. The sweep leaves it
    alone while this link is pending and holds it again if the consent is abandoned. Engine failures are logged:
    the consent then fails on the engine side and the member can try again."""
    from .membership import eligible, is_minor

    if user.mastodon_account_id or not user.email or not eligible(user) or not is_minor(user):
        return
    social = get_social_bridge()
    finder, lift = getattr(social, "find_accounts", None), getattr(social, "unsuspend_account", None)
    if finder is None or lift is None:
        return
    try:
        for a in finder(email=user.email):
            if a.get("suspended"):
                lift(str(a["id"]))
    except Exception as exc:  # noqa: BLE001
        log.warning("feed hold could not be lifted for %s: %s", user.id, type(exc).__name__)


def _take_state(db: Session, state: str) -> AccountFeedLink:
    row = db.execute(select(AccountFeedLink).where(AccountFeedLink.state == state)).scalar_one_or_none() if state else None
    if row is None:
        raise LinkError("invalid_state")
    db.delete(row)  # single use, also when the rest fails (routes answer errors, so this is committed)
    db.flush()
    if _aware(row.expires_at) < utcnow():
        raise LinkError("expired")
    return row


def forget_user(db: Session, user_id: str) -> None:
    """Drop pending links (account deletion)."""
    for row in db.execute(select(AccountFeedLink).where(AccountFeedLink.user_id == user_id)).scalars():
        db.delete(row)
    db.flush()


def finish_link(db: Session, state: str, code: str | None, error: str | None = None) -> dict[str, Any]:
    link = _take_state(db, state)
    if error or not code:
        raise LinkError("denied" if error == "access_denied" else "no_code")
    user = db.get(User, link.user_id)
    if user is None or user.status in ("banned", "deleted"):
        raise LinkError("not_allowed", 403)
    if not user.email:
        raise LinkError("no_email", 409)
    try:
        out = get_social_bridge().link_account(code, open_secret(link.code_verifier) or "", get_settings().feed_oauth_redirect_uri,
                                               expected_email=user.email)
    except Exception as exc:
        log.warning("feed link exchange failed for %s: %s", user.id, type(exc).__name__)
        raise LinkError("exchange_failed", 502) from exc
    if not out.get("email_matches"):
        raise LinkError("account_mismatch", 409)
    account_id = str(out["account_id"])
    other = db.execute(select(User).where(User.mastodon_account_id == account_id, User.id != user.id)).scalars().first()
    if other is not None:
        raise LinkError("already_linked", 409)
    user.mastodon_account_id = account_id
    prov = get_provisioning(db, user.id)
    prov.mastodon_status, prov.mastodon_error = "ok", ""
    db.flush()
    events.publish(db, "account.feed_linked", {"user_id": user.id, "account_id": account_id})
    return {"linked": True, "account_id": account_id}


def link_status(db: Session, user_id: str) -> dict[str, Any]:
    user = db.get(User, user_id)
    linked = bool(user and user.mastodon_account_id)
    return {"linked": linked, "account_id": user.mastodon_account_id if linked and user else None,
            "status": "ok" if linked else get_provisioning(db, user_id).mastodon_status}
