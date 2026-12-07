"""Provisioning, deprovisioning, export and deletion. Callers own the transaction (flush only)."""
from __future__ import annotations

import importlib
import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.bridge import get_chat_bridge, get_social_bridge
from agora.core.ids import utcnow
from agora.core.models import Group, GroupMember, User

from .models import AccountProvisioning

log = logging.getLogger("agora.account")


def _short(exc: Exception) -> str:
    return f"{type(exc).__name__}: {str(exc)[:200]}"


def get_provisioning(db: Session, user_id: str) -> AccountProvisioning:
    row = db.execute(select(AccountProvisioning).where(AccountProvisioning.user_id == user_id)).scalar_one_or_none()
    if row is None:
        row = AccountProvisioning(user_id=user_id)
        db.add(row)
        db.flush()
    return row


def provision_user(db: Session, user_id: str) -> AccountProvisioning | None:
    """Create the missing chat account and record the feed link state. Idempotent: ids already stored are kept.

    Never raises: failures are stored on the provisioning row and `retry_failed` picks them up.
    """
    user = db.get(User, user_id)
    if user is None:
        return None
    prov = get_provisioning(db, user_id)
    if user.is_agent or user.status in ("banned", "deleted"):
        prov.zulip_status = prov.mastodon_status = "skipped"  # agents act through bots, not accounts
        db.flush()
        return prov
    prov.attempts += 1
    prov.last_attempt_at = utcnow()
    email = user.email or f"{user.id}@users.agora.invalid"
    name = user.display_name or email.split("@")[0]
    if not user.zulip_user_id:
        try:
            user.zulip_user_id = get_chat_bridge().create_user(email, name)
            prov.zulip_status, prov.zulip_error = "ok", ""
            _join_group_channels(db, user)
        except Exception as exc:  # noqa: BLE001
            prov.zulip_status, prov.zulip_error = "failed", _short(exc)
            log.warning("zulip provisioning failed for %s", user_id)
    else:
        prov.zulip_status, prov.zulip_error = "ok", ""
    # Feed engine: the account is created by the engine at the member's first single sign-on and linked through
    # its OAuth consent (feedlink.py); Agora no longer creates it (LIVE-002). Until then the feed is "not linked".
    if user.mastodon_account_id:
        prov.mastodon_status, prov.mastodon_error = "ok", ""
    else:
        prov.mastodon_status, prov.mastodon_error = "not_linked", ""
    db.flush()
    return prov


def _join_group_channels(db: Session, user: User) -> None:
    """Groups joined before the chat account existed skipped the channel; add the new account now (review #16)."""
    rows = db.execute(select(Group.zulip_channel_id).join(GroupMember, GroupMember.group_id == Group.id).where(
        GroupMember.user_id == user.id, Group.zulip_channel_id.is_not(None), Group.status != "archived")).scalars().all()
    for channel_id in rows:
        try:
            get_chat_bridge().add_channel_members(channel_id, [user.zulip_user_id])
        except Exception:  # noqa: BLE001
            log.warning("could not add %s to a group channel after provisioning", user.id)


def retry_failed(db: Session) -> int:
    rows = db.execute(select(AccountProvisioning).where(
        (AccountProvisioning.zulip_status.in_(["pending", "failed"])) | (AccountProvisioning.mastodon_status.in_(["pending", "failed"])))).scalars().all()
    for row in rows:
        provision_user(db, row.user_id)
    return len(rows)


def _record(prov: AccountProvisioning, errors: list[str]) -> None:
    prov.deprovision_error = "; ".join(errors)


def deactivate_everywhere(db: Session, user: User, *, delete: bool = False) -> None:
    """Ban/delete on both servers. Errors are recorded, not raised, so a down server cannot block a safety action."""
    prov, errors = get_provisioning(db, user.id), []
    if user.zulip_user_id:
        try:
            get_chat_bridge().deactivate_user(user.zulip_user_id)
        except Exception as exc:  # noqa: BLE001
            errors.append("zulip " + _short(exc))
    if user.mastodon_account_id:
        try:
            social = get_social_bridge()
            (social.delete_account if delete else social.suspend_account)(user.mastodon_account_id)
        except Exception as exc:  # noqa: BLE001
            errors.append("mastodon " + _short(exc))
    _record(prov, errors)
    db.flush()


def reactivate_everywhere(db: Session, user: User) -> None:
    errors: list[str] = []
    chat, social = get_chat_bridge(), get_social_bridge()
    try:
        if user.zulip_user_id and hasattr(chat, "reactivate_user"):
            chat.reactivate_user(user.zulip_user_id)
        if user.mastodon_account_id and hasattr(social, "unsuspend_account"):
            social.unsuspend_account(user.mastodon_account_id)
    except Exception as exc:  # noqa: BLE001
        errors.append(_short(exc))
    _record(get_provisioning(db, user.id), errors)
    db.flush()


def ban(db: Session, user_id: str, reason: str, by: str | None) -> User | None:
    user = db.get(User, user_id)
    if user is None or user.status == "deleted":
        return None
    user.status = "banned"
    db.flush()
    events.publish(db, "user.banned", {"user_id": user_id, "reason": reason, "by": by})  # handlers.py applies it on both servers
    return user


def unban(db: Session, user_id: str, by: str | None) -> User | None:
    user = db.get(User, user_id)
    if user is None or user.status != "banned":
        return None
    user.status = "active"
    db.flush()
    events.publish(db, "user.unbanned", {"user_id": user_id, "by": by})
    return user


def delete_account(db: Session, user_id: str) -> bool:
    """Mark deleted, publish `user.deleted` (modules erase their data; handlers.py deactivates both servers), then scrub PII."""
    user = db.get(User, user_id)
    if user is None or user.status == "deleted":
        return False
    user.status = "deleted"
    db.flush()
    events.publish(db, "user.deleted", {"user_id": user_id})
    user.email, user.display_name, user.orcid = None, "Deleted user", None
    db.flush()
    return True


def user_summary(user: User) -> dict[str, Any]:
    return {"user_id": user.id, "email": user.email, "display_name": user.display_name, "orcid": user.orcid, "status": user.status,
            "zulip_user_id": user.zulip_user_id, "mastodon_account_id": user.mastodon_account_id,
            "adult_confirmed": user.adult_confirmed, "age_checked": user.age_checked or user.adult_confirmed, "is_admin": user.is_admin, "is_agent": user.is_agent,
            "owner_user_id": user.owner_user_id, "created_at": user.created_at}


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    """Own data for the export: identity map, group memberships, provisioning."""
    user = db.get(User, user_id)
    if user is None:
        return {}
    prov = get_provisioning(db, user_id)
    memberships = db.execute(select(GroupMember).where(GroupMember.user_id == user_id)).scalars().all()
    return {"user": user_summary(user),
            "group_memberships": [{"group_id": m.group_id, "role": m.role, "joined_at": m.joined_at, "left_at": m.left_at} for m in memberships],
            "provisioning": {"zulip": prov.zulip_status, "mastodon": prov.mastodon_status}}


def collect_export(db: Session, user_id: str) -> dict[str, Any]:
    """Ask every module that exposes `api.export_user_data(db, user_id)`. A failing module is reported, not fatal."""
    from agora.main import discover_modules

    out: dict[str, Any] = {}
    errors: dict[str, str] = {}
    for name in discover_modules():
        try:
            api = importlib.import_module(f"agora.modules.{name}.api")
        except ModuleNotFoundError:
            continue
        fn = getattr(api, "export_user_data", None)
        if fn is None:
            continue
        try:
            out[name] = fn(db, user_id)
        except Exception as exc:  # noqa: BLE001
            errors[name] = _short(exc)
    return {"exported_at": utcnow(), "user_id": user_id, "modules": out, "errors": errors}
