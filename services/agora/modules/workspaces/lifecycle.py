"""Workspace lifecycle state machine, billing and the `tick(db, now)` job.

requested -> awaiting_funds -> provisioning -> active -> low_balance -> grace -> paused -> (resumed) active
any non-ended state -> ended (wipe, only after explicit confirmation). Every change is written to the audit trail.
Billing charges the group wallet through `payments.api` once per 30-day period (idempotency key per period).
"""
from __future__ import annotations

import logging
import os
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.errors import Conflict
from agora.core.notify import notify

from .models import Workspace, WorkspaceCharge, WorkspaceEvent, WorkspaceKey
from .providers import ProviderError, get_provider

log = logging.getLogger("agora.workspaces")

PERIOD = timedelta(days=30)
LOW_BALANCE_WINDOW = timedelta(days=7)
TRANSITIONS: dict[str, set[str]] = {
    "requested": {"awaiting_funds", "provisioning", "ended"},
    "awaiting_funds": {"provisioning", "ended"},
    "provisioning": {"active", "failed", "ended"},
    "active": {"low_balance", "grace", "ended", "unreachable", "detached"},
    "low_balance": {"active", "grace", "ended"},
    "grace": {"active", "paused", "ended"},
    "paused": {"active", "ended"},
    "failed": {"ended", "awaiting_funds"},
    "ended": set(),
    # provider `own_server` (ownserver.py): enrolling -> active -> unreachable -> detached
    "enrolling": {"active", "detached"},
    "unreachable": {"active", "detached"},
    "detached": set(),
}
LIVE_STATES = ("requested", "awaiting_funds", "provisioning", "active", "low_balance", "grace", "paused", "failed",
               "enrolling", "unreachable")


def _aware(dt: datetime | None) -> datetime | None:
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


def audit(db: Session, ws: Workspace, action: str, actor_id: str | None = None, details: dict | None = None,
          from_state: str | None = None, to_state: str | None = None) -> None:
    db.add(WorkspaceEvent(workspace_id=ws.id, actor_id=actor_id, action=action, from_state=from_state,
                          to_state=to_state, details=details or {}))


def transition(db: Session, ws: Workspace, to: str, action: str, actor_id: str | None = None,
               details: dict | None = None) -> None:
    if to not in TRANSITIONS.get(ws.state, set()):
        raise Conflict(f"cannot go from {ws.state} to {to}")
    frm = ws.state
    ws.state = to
    audit(db, ws, action, actor_id, details, frm, to)
    db.flush()
    events.publish(db, "workspaces.state_changed", {"workspace_id": ws.id, "group_id": ws.group_id,
                                                    "from": frm, "to": to, "action": action})


# ---- payments (lazy, degrade gracefully) -------------------------------------------------------------

def ensure_wallet(db: Session, ws: Workspace) -> str | None:
    if ws.wallet_id:
        return ws.wallet_id
    try:
        from agora.modules.payments import api as payments
    except Exception:  # noqa: BLE001
        return None
    ws.wallet_id = payments.get_or_create_wallet(db, "group", ws.group_id, ws.currency)["wallet_id"]
    return ws.wallet_id


def balance(db: Session, ws: Workspace) -> int:
    wid = ensure_wallet(db, ws)
    if wid is None:
        return 0
    from agora.modules.payments import api as payments

    return int(payments.wallet_balance(db, wid))


def charge_period(db: Session, ws: Workspace) -> bool:
    """Charge the period `ws.billing_period` once. Returns True if that period is (now) paid."""
    period = ws.billing_period
    existing = db.execute(select(WorkspaceCharge).where(WorkspaceCharge.workspace_id == ws.id,
                                                        WorkspaceCharge.period == period)).scalar_one_or_none()
    if existing is None:
        wid = ensure_wallet(db, ws)
        if wid is None:
            return False
        from agora.modules.payments import api as payments

        key = f"workspace:{ws.id}:period:{period}"
        memo = f"Workspace server, period {period + 1} ({ws.provider} {ws.plan})"
        if not payments.charge_wallet(db, wid, ws.monthly_price_minor, memo, key):
            return False
        db.add(WorkspaceCharge(workspace_id=ws.id, period=period, amount_minor=ws.monthly_price_minor,
                               idempotency_key=key))
        audit(db, ws, "charged", details={"period": period, "amount_minor": ws.monthly_price_minor})
    ws.billing_period = period + 1
    return True


# ---- provider actions ---------------------------------------------------------------------------------

def _recipients(db: Session, ws: Workspace) -> list[str]:
    return [k.age_recipient for k in db.execute(select(WorkspaceKey).where(WorkspaceKey.workspace_id == ws.id))
            .scalars().all()]


def _mesh_for(db: Session, ws: Workspace) -> tuple[str, dict | None]:
    """Default: the rented server joins the group's private mesh and exposes nothing publicly (set
    AGORA_WORKSPACES_ACCESS=public for public Caddy TLS). Falls back to public if the mesh is unavailable.
    Manual providers (days of delay) always use public: the one-time key would expire."""
    import os

    if os.environ.get("AGORA_WORKSPACES_ACCESS", "mesh") != "mesh" or ws.provider == "manual":
        return "public", None
    try:
        from . import mesh as meshmod
        from .models import MeshDevice
        from .ownserver import login_server, mesh_domain

        provider = meshmod.get_mesh_provider()
        provider.ensure_group(ws.group_id)
        key = provider.create_key(ws.group_id, "server", timedelta(hours=1))
        node = f"ws-{ws.id[:12]}"
        ws.hostname = f"{node}.{mesh_domain()}"
        db.add(MeshDevice(workspace_id=ws.id, group_id=ws.group_id, user_id=None, kind="server", label="server",
                          node_name=node, key_id=key.id, key_expires_at=key.expires_at, state="pending"))
        audit(db, ws, "mesh_key_issued", details={"kind": "server"})
        return "mesh", {"login_server": login_server(), "node_name": node, "auth_key": key.key,
                        "manage_firewall": True}
    except Exception:
        log.exception("mesh unavailable for workspace %s; using public access", ws.id)
        return "public", None


def _catalog_url() -> str:
    from agora.core.config import get_settings

    from .installs import catalog_url

    return catalog_url(os.environ.get("AGORA_PUBLIC_URL") or get_settings().public_base_url)


def start_provisioning(db: Session, ws: Workspace, now: datetime) -> None:
    from .templates import render_cloud_init

    access, mesh = _mesh_for(db, ws)
    user_data = render_cloud_init(workspace_id=ws.id, template=ws.template, hostname=ws.hostname,
                                  recipients=_recipients(db, ws), upload_rules=list(ws.upload_rules or []),
                                  access=access, mesh=mesh, installs=ws.installs or None,
                                  catalog_url=_catalog_url())
    provider = get_provider(ws.provider, db, ws.id)
    try:
        ws.instance_id = provider.create_instance(ws.region, ws.plan, user_data, f"agora-ws-{ws.id[:12]}")
    except ProviderError as exc:
        log.warning("workspace %s create failed: %s", ws.id, exc)
        ws.billing_period -= 1  # the paid period is kept (charge row stays) and reused on retry
        transition(db, ws, "provisioning", "provisioning_started")
        transition(db, ws, "failed", "provision_failed", details={"error": str(exc)[:200]})
        return
    ws.paid_until = now + PERIOD
    transition(db, ws, "provisioning", "provisioning_started", details={"provider": ws.provider})


def _members_notify(db: Session, ws: Workspace, kind: str, title: str, body: str) -> None:
    from agora.core.groups import member_ids

    for uid in member_ids(db, ws.group_id, humans_only=True):
        notify(db, uid, kind, title, body, {"workspace_id": ws.id, "group_id": ws.group_id})


def _post_url(db: Session, ws: Workspace) -> None:
    if ws.url_posted:
        return
    try:
        from agora.core.groups import post_to_group

        post_to_group(db, ws.group_id, f"Your group workspace is ready: https://{ws.hostname}\n"
                      "Admins: download your encrypted keys from /.well-known/agora-keys/bundle.age and decrypt "
                      "them on your own device. Agora cannot read this workspace.", topic="workspace")
        ws.url_posted = True
    except Exception:
        log.exception("could not post workspace link")


def pause(db: Session, ws: Workspace, actor_id: str | None = None) -> None:
    """Snapshot FIRST, then halt. Never deletes anything."""
    provider = get_provider(ws.provider, db, ws.id)
    if ws.instance_id:
        sid = provider.snapshot(ws.instance_id, f"agora-ws {ws.id} instance {ws.instance_id} pause")
        ws.snapshot_ids = [*(ws.snapshot_ids or []), sid]
        provider.halt(ws.instance_id)
    transition(db, ws, "paused", "paused", actor_id, {"snapshot_ids": ws.snapshot_ids})
    _members_notify(db, ws, "workspaces.paused", "Workspace paused",
                    "The wallet ran out after the grace period. A snapshot was taken; nothing was deleted. "
                    "Top up the group wallet to resume.")


def resume(db: Session, ws: Workspace, now: datetime, actor_id: str | None = None) -> bool:
    if ws.state != "paused":
        raise Conflict("workspace is not paused")
    if not charge_period(db, ws):
        return False
    if ws.instance_id:
        get_provider(ws.provider, db, ws.id).resume(ws.instance_id)
    ws.paid_until = now + PERIOD
    ws.grace_until = None
    transition(db, ws, "active", "resumed", actor_id)
    _members_notify(db, ws, "workspaces.resumed", "Workspace resumed",
                    "An admin must unlock the encrypted volume again with `agora-unlock`.")
    return True


# ---- the job ------------------------------------------------------------------------------------------

def try_fund_and_start(db: Session, ws: Workspace, now: datetime) -> None:
    if charge_period(db, ws):
        start_provisioning(db, ws, now)
    elif ws.state == "requested":
        transition(db, ws, "awaiting_funds", "awaiting_funds",
                   details={"needed_minor": ws.monthly_price_minor})


def tick_one(db: Session, ws: Workspace, now: datetime) -> None:
    if ws.provider == "own_server":  # no billing, no provider: heartbeats decide (ownserver.py)
        from . import ownserver

        ownserver.tick_one(db, ws, now)
        return
    if ws.state in ("requested", "awaiting_funds"):
        try_fund_and_start(db, ws, now)
        return
    if ws.state == "provisioning":
        st = get_provider(ws.provider, db, ws.id).get_status(ws.instance_id or "")
        if st.status == "running":
            ws.main_ip = st.main_ip
            transition(db, ws, "active", "provisioned", details={"main_ip": st.main_ip})
            _post_url(db, ws)
        return
    if ws.state == "paused":
        if balance(db, ws) >= ws.monthly_price_minor:
            resume(db, ws, now)
        return
    if ws.state not in ("active", "low_balance", "grace"):
        return
    paid_until = _aware(ws.paid_until) or now
    if paid_until <= now:  # a new period is due
        if charge_period(db, ws):
            ws.paid_until = paid_until + PERIOD
            ws.grace_until = None
            if ws.state != "active":
                transition(db, ws, "active", "renewed")
            return
        if ws.state != "grace":
            ws.grace_until = paid_until + timedelta(days=ws.grace_days)
            transition(db, ws, "grace", "grace_started", details={"grace_until": ws.grace_until.isoformat()})
            _members_notify(db, ws, "workspaces.grace", "Workspace payment overdue",
                            f"Top up the group wallet within {ws.grace_days} days or the server will be "
                            "snapshotted and paused (never silently deleted).")
        elif now >= (_aware(ws.grace_until) or now):
            pause(db, ws)
        return
    bal = balance(db, ws)
    if ws.state == "active" and bal < ws.monthly_price_minor and paid_until - now <= LOW_BALANCE_WINDOW:
        if ws.low_balance_notified_period != ws.billing_period:
            ws.low_balance_notified_period = ws.billing_period
            transition(db, ws, "low_balance", "low_balance_reminder", details={"balance_minor": bal})
            _members_notify(db, ws, "workspaces.low_balance", "Workspace wallet is low",
                            "The group wallet does not cover next month's server. Please add your share.")
    elif ws.state == "low_balance" and bal >= ws.monthly_price_minor:
        transition(db, ws, "active", "balance_restored")


def tick(db: Session, now: datetime | None = None) -> int:
    """Run billing and lifecycle for every live workspace. Safe to run as often as you like."""
    now = now or datetime.now(UTC)
    rows = db.execute(select(Workspace).where(Workspace.state.in_(LIVE_STATES))).scalars().all()
    for ws in rows:
        try:
            tick_one(db, ws, now)
        except Exception:
            log.exception("workspace tick failed for %s", ws.id)
    db.flush()
    return len(rows)
