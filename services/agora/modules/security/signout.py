""""Sign out everywhere" (third-pass audit N6): cut off every credential a thief could still hold.

What one call does, in the caller's transaction (database only, so it is all-or-nothing):
- revokes every "Connect your AI" grant and agent token (byoagent.api.revoke_credentials_for_owner);
- deletes every push registration (notifications.api.forget_push_devices);
- queues, on the side-effect outbox, the Keycloak "log out all sessions" call (ends web, phone and engine single
  sign-on sessions and their refresh tokens) and, where the engine bridge offers it, ending the member's chat and
  feed engine sessions. Outbox rows run right after commit and are retried with backoff until they succeed, so a
  Keycloak outage never leaves the local revocations undone and the logout still happens once Keycloak is back.
- publishes security.session_ended {scope: "all"} for any other subscriber.

What it cannot do (reported as "not_supported" in the answer, never claimed): the chat engine's REST API has no
admin call to rotate another member's API key or end their sessions, and the feed engine none to revoke a member's
own app tokens (see docs/NEEDS_HUMAN.md). Those close only with the forward-auth front door (audit recommendation 1).
"""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import Session

from agora.core import events, sideeffects
from agora.core.bridge import get_chat_bridge, get_social_bridge
from agora.core.ids import new_id
from agora.core.models import User

from . import keycloak

log = logging.getLogger("agora.security.signout")
LOGOUT_KIND = "security.keycloak_logout_all"
ENGINE_KIND = "security.engine_signout"
CHAT_METHOD, FEED_METHOD = "end_user_sessions", "revoke_user_tokens"  # optional bridge capabilities


def _engine_supported(target: str) -> bool:
    bridge = get_chat_bridge() if target == "chat" else get_social_bridge()
    return callable(getattr(bridge, CHAT_METHOD if target == "chat" else FEED_METHOD, None))


def _local(db: Session, user_id: str) -> dict[str, int]:
    from agora.modules.byoagent import api as byoagent
    from agora.modules.notifications import api as notifications

    out = dict(byoagent.revoke_credentials_for_owner(db, user_id))
    out["push_devices"] = notifications.forget_push_devices(db, user_id)
    return out


def sign_out_everywhere(db: Session, user_id: str, sub: str | None) -> dict[str, Any]:
    """`sub` is the Keycloak subject (None for dev users without one when Keycloak is configured)."""
    ended: int | None = None
    if sub:
        try:  # read only, for the count shown to the member; the logout itself goes through the outbox
            ended = len(keycloak.get_admin().list_sessions(sub))
        except keycloak.KeycloakUnavailable:
            log.warning("sign out everywhere: session count unavailable; logout queued")
        sideeffects.enqueue(db, LOGOUT_KIND, {"user_id": user_id, "sub": sub}, key=f"{LOGOUT_KIND}:{user_id}:{new_id()}")
    revoked = _local(db, user_id)
    user = db.get(User, user_id)
    engines: dict[str, str] = {}
    for target, engine_id in (("chat", user.zulip_user_id if user else None),
                              ("feed", user.mastodon_account_id if user else None)):
        if not engine_id:
            engines[target] = "no_account"
        elif not _engine_supported(target):
            engines[target] = "not_supported"
        else:
            sideeffects.enqueue(db, ENGINE_KIND, {"user_id": user_id, "target": target},
                                key=f"{ENGINE_KIND}:{user_id}:{target}:{new_id()}")
            engines[target] = "queued"
    events.publish(db, "security.session_ended", {"user_id": user_id, "scope": "all"})
    return {"ended": ended, "sign_in": "queued" if sub else "no_sign_in_account", "revoked": revoked, **engines}


@sideeffects.handler(LOGOUT_KIND)
def _logout_all(db: Session, payload: dict[str, Any]) -> None:
    keycloak.get_admin().logout_all(str(payload["sub"]))  # idempotent; raises KeycloakUnavailable -> retried


@sideeffects.handler(ENGINE_KIND)
def _engine_signout(db: Session, payload: dict[str, Any]) -> None:
    user = db.get(User, str(payload["user_id"]))
    if user is None:
        return
    if payload.get("target") == "chat" and user.zulip_user_id:
        fn = getattr(get_chat_bridge(), CHAT_METHOD, None)
        if callable(fn):
            fn(user.zulip_user_id)
    elif payload.get("target") == "feed" and user.mastodon_account_id:
        fn = getattr(get_social_bridge(), FEED_METHOD, None)
        if callable(fn):
            fn(user.mastodon_account_id)
