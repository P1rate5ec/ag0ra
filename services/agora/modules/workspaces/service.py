"""Workspace logic: create, keys, upload rules (by vote), fair-share split, export requests, end and wipe."""
from __future__ import annotations

import logging
import os
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import groups
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.notify import notify

from . import keys as keymod
from .lifecycle import LIVE_STATES, audit, ensure_wallet, transition, try_fund_and_start
from .models import ExportRequest, OperatorTask, Workspace, WorkspaceEvent, WorkspaceKey
from .providers import get_provider
from .templates import TEMPLATES, UPLOAD_RULES, rules_config

log = logging.getLogger("agora.workspaces")
HONEST_PROMISE = ("Your group's workspace is yours. We can't read it, we don't scan it, and we only act on a "
                  "server when the law or the hosting provider requires it.")
PURCHASE = {"channel": "web", "in_app_purchase": False,
            "note": "Workspaces are bought on the web. The mobile app is for using them."}
ACTION_SET_RULES = "workspaces.set_upload_rules"
ACTION_END = "workspaces.end"


def _domain() -> str:
    return os.environ.get("AGORA_WORKSPACES_DOMAIN", "ws.agora.invalid")


def get_workspace(db: Session, workspace_id: str) -> Workspace:
    ws = db.get(Workspace, workspace_id)
    if ws is None:
        raise NotFound("workspace not found")
    return ws


def live_workspace_for_group(db: Session, group_id: str) -> Workspace | None:
    return db.execute(select(Workspace).where(Workspace.group_id == group_id, Workspace.state.in_(LIVE_STATES))
                      .order_by(Workspace.created_at.desc())).scalars().first()


def workspace_dict(db: Session, ws: Workspace) -> dict:
    ks = db.execute(select(WorkspaceKey).where(WorkspaceKey.workspace_id == ws.id)).scalars().all()
    extra = {}
    if ws.provider == "own_server":
        from . import ownserver

        extra = {"own_server": ownserver.public_view(db, ws)}
    return {
        **extra,
        "id": ws.id, "group_id": ws.group_id, "state": ws.state, "provider": ws.provider, "region": ws.region,
        "country": ws.country, "plan": ws.plan, "template": ws.template,
        "monthly_price_minor": ws.monthly_price_minor, "currency": ws.currency,
        "url": f"https://{ws.hostname}" if ws.state in ("active", "low_balance", "grace", "unreachable") else None,
        "hostname": ws.hostname, "upload_rules": list(ws.upload_rules or []), "wallet_id": ws.wallet_id,
        "paid_until": ws.paid_until.isoformat() if ws.paid_until else None,
        "grace_until": ws.grace_until.isoformat() if ws.grace_until else None, "grace_days": ws.grace_days,
        "billing_split": ws.billing_split or {"mode": "equal"}, "shamir_policy": ws.shamir_policy or None,
        "admin_keys": [{"user_id": k.user_id, "fingerprint": k.fingerprint} for k in ks],
        "installs": ws.installs or None, "end_requested": ws.end_requested_at is not None, "purchase": PURCHASE, "privacy": HONEST_PROMISE,
    }


def catalog(db: Session, provider_name: str = "fake", with_installs: bool = False) -> dict:
    p = get_provider(provider_name, db)
    return {
        "provider": provider_name, "automatic": p.automatic,
        "regions": [r.__dict__ for r in p.list_regions()],
        "plans": [pl.__dict__ for pl in p.list_plans()],
        "templates": [{"id": k, "label": v["label"]} for k, v in TEMPLATES.items()],
        "upload_rules": list(UPLOAD_RULES), "purchase": PURCHASE, "privacy": HONEST_PROMISE,
    } | ({"installs": _installs_catalog()} if with_installs else {})


def _installs_catalog() -> dict | None:
    from . import installs

    try:
        return installs.web_catalog()
    except (OSError, ValueError, KeyError):
        log.exception("agora-install catalogue unreadable")
        return None


def check_installs(installs: dict | None) -> dict:
    from . import installs as inst

    try:
        return inst.validate(**(installs or {}))
    except ValueError as exc:
        raise BadRequest(str(exc)) from exc


def _check_rules(rules: list[str]) -> list[str]:
    bad = [r for r in rules if r not in UPLOAD_RULES]
    if bad:
        raise BadRequest(f"unknown upload rules: {bad}")
    return sorted(set(rules))


def _store_key(db: Session, ws: Workspace, user_id: str, public_key: str) -> WorkspaceKey:
    raw = keymod.parse_public_key(public_key)
    row = db.execute(select(WorkspaceKey).where(WorkspaceKey.workspace_id == ws.id,
                                                WorkspaceKey.user_id == user_id)).scalar_one_or_none()
    if row is None:
        row = WorkspaceKey(workspace_id=ws.id, user_id=user_id)
        db.add(row)
    row.age_recipient = keymod.to_age_recipient(raw)
    row.fingerprint = keymod.fingerprint(raw)
    return row


def create_workspace(
    db: Session, group_id: str, actor_id: str, *, region: str, plan: str, template: str,
    admin_keys: list[dict], upload_rules: list[str] | None = None, provider: str = "fake",
    grace_days: int = 14, billing_split: dict | None = None, now: datetime | None = None,
    installs: dict | None = None,
) -> Workspace:
    groups.require_group_admin(db, group_id, actor_id)
    if provider == "own_server":
        raise BadRequest("own servers are enrolled with POST /groups/{id}/own-server")
    if live_workspace_for_group(db, group_id) is not None:
        raise Conflict("this group already has a workspace")
    if template not in TEMPLATES:
        raise BadRequest("unknown template")
    if not 1 <= grace_days <= 60:
        raise BadRequest("grace_days must be 1..60")
    prov = get_provider(provider, db)
    reg, pl = prov.region(region), prov.plan(plan)
    if reg is None or pl is None:
        raise BadRequest("unknown region or plan")
    if pl.regions and region not in pl.regions:
        raise BadRequest("plan not offered in that region")
    if not admin_keys:
        raise BadRequest("at least one admin public key is required")
    for k in admin_keys:
        m = groups.membership(db, group_id, k.get("user_id", ""))
        if m is None or m.role != "admin":
            raise BadRequest("keys may only be registered for group admins")
    sel = check_installs(installs)
    ws = Workspace(group_id=group_id, created_by=actor_id, provider=provider, region=region, country=reg.country,
                   plan=plan, template=template, monthly_price_minor=pl.monthly_price_minor, currency=pl.currency,
                   upload_rules=_check_rules(upload_rules or []), grace_days=grace_days,
                   billing_split=_check_split(db, group_id, billing_split or {"mode": "equal"}), installs=sel or None)
    db.add(ws)
    db.flush()
    ws.hostname = f"ws-{ws.id[:12]}.{_domain()}"
    for k in admin_keys:
        _store_key(db, ws, k["user_id"], k.get("public_key", ""))
    audit(db, ws, "requested", actor_id, {"region": region, "plan": plan, "template": template,
                                          "bundles": (sel or {}).get("bundles", [])}, None, "requested")
    db.flush()
    ensure_wallet(db, ws)
    try_fund_and_start(db, ws, now or datetime.now(UTC))
    return ws


def register_key(db: Session, ws: Workspace, user_id: str, public_key: str) -> WorkspaceKey:
    groups.require_group_admin(db, ws.group_id, user_id)
    row = _store_key(db, ws, user_id, public_key)
    audit(db, ws, "key_registered", user_id, {"fingerprint": row.fingerprint})
    db.flush()
    return row


# ---- upload rules: by vote, admin-only fallback -------------------------------------------------------

def apply_rules(db: Session, ws: Workspace, rules: list[str], actor_id: str | None, via: str) -> None:
    ws.upload_rules = _check_rules(rules)
    audit(db, ws, "upload_rules_changed", actor_id, {"rules": ws.upload_rules, "via": via})
    db.flush()


def _governance():
    try:
        from agora.modules.governance import api as gov
    except Exception:  # noqa: BLE001
        return None
    register_governance_actions(gov)
    return gov


def change_rules(db: Session, ws: Workspace, actor_id: str, rules: list[str]) -> dict:
    groups.require_member(db, ws.group_id, actor_id)
    rules = _check_rules(rules)
    gov = _governance()
    if gov is not None:
        proposal = gov.propose(db, ws.group_id, actor_id, ACTION_SET_RULES, {"workspace_id": ws.id, "rules": rules},
                               f"Workspace upload rules: {', '.join(rules) or 'none'}")
        audit(db, ws, "upload_rules_proposed", actor_id, {"rules": rules, "proposal_id": proposal.get("id")})
        return {"status": "proposed", "proposal": proposal}
    groups.require_group_admin(db, ws.group_id, actor_id)  # fallback: admins decide
    apply_rules(db, ws, rules, actor_id, "admin")
    return {"status": "applied", "rules": ws.upload_rules}


def rules_config_for(ws: Workspace) -> dict:
    return {"path": "/etc/agora/upload-rules.json", "content": rules_config(list(ws.upload_rules or [])),
            "apply_with": "sudo agora-set-rules < upload-rules.json",
            "note": "Agora does not scan anything. These rules run on your group's server only."}


# ---- fair-share billing --------------------------------------------------------------------------------

def _check_split(db: Session, group_id: str, split: dict) -> dict:
    mode = split.get("mode", "equal")
    members = set(groups.member_ids(db, group_id, humans_only=True))
    if mode == "equal":
        return {"mode": "equal"}
    if mode == "usage":  # shares follow the latest usage report (basis points); equal until one exists
        return {"mode": "usage"}
    if mode == "one_payer":
        if split.get("payer_id") not in members:
            raise BadRequest("payer must be a member")
        return {"mode": "one_payer", "payer_id": split["payer_id"]}
    if mode == "custom":
        shares = {str(k): int(v) for k, v in (split.get("shares") or {}).items()}
        if not shares or any(v < 0 for v in shares.values()) or sum(shares.values()) == 0:
            raise BadRequest("custom shares need positive weights")
        if not set(shares) <= members:
            raise BadRequest("shares may only name members")
        return {"mode": "custom", "shares": shares}
    raise BadRequest("mode must be equal, one_payer, custom or usage")


def set_split(db: Session, ws: Workspace, actor_id: str, split: dict) -> dict:
    groups.require_group_admin(db, ws.group_id, actor_id)
    ws.billing_split = _check_split(db, ws.group_id, split)
    audit(db, ws, "billing_split_changed", actor_id, {"mode": ws.billing_split["mode"]})
    return ws.billing_split


def member_shares(db: Session, ws: Workspace) -> dict[str, int]:
    """Suggested monthly contribution per member (minor units); sums exactly to the monthly price."""
    split = ws.billing_split or {"mode": "equal"}
    total = ws.monthly_price_minor
    if split.get("mode") == "usage":
        from .fairshare import usage_shares

        return usage_shares(db, ws)
    if split.get("mode") == "one_payer":
        return {split["payer_id"]: total}
    if split.get("mode") == "custom":
        weights = {k: v for k, v in split["shares"].items() if v > 0}
    else:
        weights = {uid: 1 for uid in sorted(groups.member_ids(db, ws.group_id, humans_only=True))}
    wsum = sum(weights.values())
    base = {k: total * v // wsum for k, v in weights.items()}
    rest = total - sum(base.values())
    order = sorted(weights, key=lambda k: (-(total * weights[k] % wsum), k))  # largest remainder
    for k in order[:rest]:
        base[k] += 1
    return base


def set_shamir_policy(db: Session, ws: Workspace, actor_id: str, k: int, n: int) -> dict:
    groups.require_group_admin(db, ws.group_id, actor_id)
    humans = len(groups.member_ids(db, ws.group_id, humans_only=True))
    if not (2 <= k <= n <= min(humans, 255)):
        raise BadRequest("need 2 <= k <= n <= number of human members")
    ws.shamir_policy = {"k": k, "n": n}
    audit(db, ws, "shamir_policy_set", actor_id, ws.shamir_policy)
    return ws.shamir_policy


# ---- export, end and wipe ------------------------------------------------------------------------------

def request_export(db: Session, ws: Workspace, user_id: str) -> ExportRequest:
    groups.require_member(db, ws.group_id, user_id)
    req = ExportRequest(workspace_id=ws.id, user_id=user_id)
    db.add(req)
    db.flush()
    audit(db, ws, "export_requested", user_id, {"export_request_id": req.id})
    for m in groups.member_ids(db, ws.group_id, humans_only=True):
        mem = groups.membership(db, ws.group_id, m)
        if mem and mem.role == "admin":
            notify(db, m, "workspaces.export_requested", "A member asked for a data export",
                   "Run `agora-export` on the workspace server, or help them download their files.",
                   {"workspace_id": ws.id, "export_request_id": req.id})
    return req


def request_end(db: Session, ws: Workspace, actor_id: str) -> dict:
    groups.require_group_admin(db, ws.group_id, actor_id)
    if ws.state == "ended":
        raise Conflict("workspace already ended")
    ws.end_requested_by, ws.end_requested_at = actor_id, datetime.now(UTC)
    audit(db, ws, "end_requested", actor_id)
    gov = _governance()
    if gov is not None:
        proposal = gov.propose(db, ws.group_id, actor_id, ACTION_END, {"workspace_id": ws.id},
                               "End the workspace and wipe the server and all snapshots")
        return {"status": "proposed", "proposal": proposal}
    group = groups.get_group(db, ws.group_id)
    return {"status": "awaiting_confirmation",
            "confirm_with": f"POST /v1/workspaces/{ws.id}/end/confirm {{\"confirm\": \"{group.name}\"}}"}


def confirm_end(db: Session, ws: Workspace, actor_id: str, confirm: str) -> None:
    groups.require_group_admin(db, ws.group_id, actor_id)
    if ws.end_requested_at is None:
        raise Conflict("ask to end the workspace first")
    if _governance() is not None:
        raise Forbidden("this group decides by vote; the wipe runs when the vote passes")
    if confirm != groups.get_group(db, ws.group_id).name:
        raise BadRequest("type the group's exact name to confirm the wipe")
    wipe(db, ws, actor_id, via="admin_confirmation")


def wipe(db: Session, ws: Workspace, actor_id: str | None, via: str) -> None:
    """Destroy the server and every snapshot. Irreversible; only after explicit confirmation or a passed vote."""
    if ws.state == "ended":
        return
    if ws.provider == "own_server":  # we never wipe a group's own machine: ending means detaching
        from . import ownserver

        ownserver.detach(db, ws, actor_id, via)
        return
    provider = get_provider(ws.provider, db, ws.id)
    snaps = set(ws.snapshot_ids or [])
    if not ws.instance_id and ws.state == "provisioning":  # rented but not yet recorded: find it by its label
        from .lifecycle import instance_label

        ws.instance_id = provider.find_by_label(instance_label(ws))
    if ws.instance_id:
        snaps |= {s.id for s in provider.list_snapshots(ws.instance_id)}
        provider.destroy(ws.instance_id)
    for sid in sorted(snaps):
        provider.delete_snapshot(sid)
    transition(db, ws, "ended", "wiped", actor_id, {"via": via, "snapshots_deleted": len(snaps)})
    ws.snapshot_ids = []
    try:
        groups.post_to_group(db, ws.group_id, "The group workspace was ended and its server wiped.", topic="workspace")
    except Exception:
        log.exception("could not post wipe notice")


# ---- governance handlers -------------------------------------------------------------------------------

def _on_rules_vote(db: Session, proposal: dict) -> dict:
    ws = get_workspace(db, proposal["payload"]["workspace_id"])
    if ws.group_id != proposal.get("group_id"):
        return {"ok": False, "error": "group mismatch"}
    apply_rules(db, ws, proposal["payload"]["rules"], None, f"vote:{proposal.get('id')}")
    return {"ok": True, "rules": ws.upload_rules}


def _on_end_vote(db: Session, proposal: dict) -> dict:
    ws = get_workspace(db, proposal["payload"]["workspace_id"])
    if ws.group_id != proposal.get("group_id"):
        return {"ok": False, "error": "group mismatch"}
    wipe(db, ws, None, f"vote:{proposal.get('id')}")
    return {"ok": True}


def register_governance_actions(gov) -> None:
    gov.register_action(ACTION_SET_RULES, _on_rules_vote)
    gov.register_action(ACTION_END, _on_end_vote)


# ---- operator tasks (manual providers) -----------------------------------------------------------------

def complete_task(db: Session, task_id: str, staff_id: str, result: dict) -> OperatorTask:
    task = db.get(OperatorTask, task_id)
    if task is None:
        raise NotFound("task not found")
    task.status, task.completed_by = "done", staff_id
    task.result = {k: result[k] for k in ("status", "main_ip", "instance_ref") if k in result}
    db.flush()
    return task


def events_for(db: Session, ws: Workspace) -> list[dict]:
    rows = db.execute(select(WorkspaceEvent).where(WorkspaceEvent.workspace_id == ws.id)
                      .order_by(WorkspaceEvent.created_at)).scalars().all()
    return [{"action": e.action, "from": e.from_state, "to": e.to_state, "actor_id": e.actor_id,
             "details": e.details, "at": e.created_at.isoformat()} for e in rows]
