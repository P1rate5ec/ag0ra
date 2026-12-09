"""HTTP routes for group workspaces. Membership is checked on every route."""
from __future__ import annotations

import os
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Header, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import groups
from agora.core.auth import Principal, get_principal, require_admin, require_human
from agora.core.config import get_settings
from agora.core.db import get_db
from agora.core.errors import Forbidden, NotFound
from agora.modules.staffaudit import api as staffaudit
from agora.modules.tripwire.api import exports_open

from . import lifecycle, service
from .installs import InstallsIn
from .models import OperatorTask

router = APIRouter(prefix="/workspaces", tags=["workspaces"])
MOBILE_CLIENTS = {"ios", "android", "mobile"}


def default_provider() -> str:
    """Provider used when a client names none (the web form sends the catalog's): Vultr when it is switched on, the
    manual (operator-run) provider in production otherwise, and the in-memory fake in dev and tests."""
    s = get_settings()
    if s.workspaces_enable_real_provider.strip() == "1" and os.environ.get("AGORA_WORKSPACES_VULTR_API_KEY"):
        return "vultr"
    return "manual" if s.is_production else "fake"


class AdminKey(BaseModel):
    user_id: str
    public_key: str = Field(description="X25519 public key: base64 of 32 bytes, or an age1... recipient")


class CreateIn(InstallsIn):
    region: str
    plan: str
    template: str
    admin_keys: list[AdminKey]
    upload_rules: list[str] = Field(default=[])
    provider: str | None = None  # None: the server's default (default_provider())
    grace_days: int = 14
    billing_split: dict | None = None


class KeyIn(BaseModel):
    public_key: str


class RulesIn(BaseModel):
    rules: list[str]


class SplitIn(BaseModel):
    mode: str
    payer_id: str | None = None
    shares: dict[str, int] | None = None


class ShamirIn(BaseModel):
    k: int
    n: int


class ConfirmIn(BaseModel):
    confirm: str


class TaskDoneIn(BaseModel):
    status: str = "running"
    main_ip: str | None = None
    instance_ref: str | None = None


def _member_ws(db: Session, workspace_id: str, p: Principal):
    ws = service.get_workspace(db, workspace_id)
    groups.require_member(db, ws.group_id, p.user_id)
    return ws


@router.get("/catalog")
def get_catalog(provider: str | None = None, installs: bool = False, db: Session = Depends(get_db),
                p: Principal = Depends(get_principal)):
    """`installs=true` adds the tool-bundle catalogue (fields, bundles, their tools; ~100 KB) for the create form."""
    if provider not in ("fake", "vultr", "manual"):
        provider = default_provider()
    return service.catalog(db, provider, with_installs=installs)


@router.get("/installs/catalog.json", include_in_schema=True)
def installs_catalog_file():
    """agora-install's catalogue, byte for byte. Public (no secrets in it): a new workspace downloads it at first
    boot and checks it against the SHA-256 pinned in its user-data."""
    from . import installs

    if not installs.available():
        raise NotFound("catalogue not available")
    return Response(installs.catalog_bytes(), media_type="application/json",
                    headers={"X-Catalog-SHA256": installs.catalog_sha256(), "Cache-Control": "public, max-age=300"})


@router.post("/groups/{group_id}", status_code=201)
def create(group_id: str, body: CreateIn, db: Session = Depends(get_db), p: Principal = Depends(require_human),
           x_agora_client: str | None = Header(default=None)):
    if (x_agora_client or "").lower() in MOBILE_CLIENTS:
        raise Forbidden("workspaces are bought on the web; the mobile app is for using them")
    body.provider = body.provider or default_provider()
    if body.provider not in ("fake", "vultr", "manual"):
        raise Forbidden("unknown provider")
    if body.provider == "fake" and get_settings().is_production:
        raise Forbidden("the fake server provider is for dev and tests only; use vultr or manual")
    ws = service.create_workspace(
        db, group_id, p.user_id, region=body.region, plan=body.plan, template=body.template,
        admin_keys=[k.model_dump() for k in body.admin_keys], upload_rules=body.upload_rules,
        provider=body.provider, grace_days=body.grace_days, billing_split=body.billing_split,
        installs=body.selection())
    return service.workspace_dict(db, ws)


@router.get("/groups/{group_id}")
def for_group(group_id: str, db: Session = Depends(get_db), p: Principal = Depends(get_principal)):
    groups.require_member(db, group_id, p.user_id)
    ws = service.live_workspace_for_group(db, group_id)
    return {"workspace": service.workspace_dict(db, ws) if ws else None, "purchase": service.PURCHASE}


@router.get("/{workspace_id}")
def get_one(workspace_id: str, db: Session = Depends(get_db), p: Principal = Depends(get_principal)):
    return service.workspace_dict(db, _member_ws(db, workspace_id, p))


@router.get("/{workspace_id}/events")
def audit_trail(workspace_id: str, db: Session = Depends(get_db), p: Principal = Depends(get_principal)):
    return {"events": service.events_for(db, _member_ws(db, workspace_id, p))}


@router.put("/{workspace_id}/keys/me")
def register_my_key(workspace_id: str, body: KeyIn, db: Session = Depends(get_db),
                    p: Principal = Depends(require_human)):
    ws = _member_ws(db, workspace_id, p)
    row = service.register_key(db, ws, p.user_id, body.public_key)
    return {"fingerprint": row.fingerprint,
            "note": "Keys added after setup do not get the bundle automatically: an existing admin re-encrypts it "
                    "on the server with `age -R /etc/agora/recipients.txt`."}


@router.put("/{workspace_id}/upload-rules")
def change_rules(workspace_id: str, body: RulesIn, db: Session = Depends(get_db),
                 p: Principal = Depends(require_human)):
    return service.change_rules(db, _member_ws(db, workspace_id, p), p.user_id, body.rules)


@router.get("/{workspace_id}/upload-rules/config")
def rules_config(workspace_id: str, db: Session = Depends(get_db), p: Principal = Depends(get_principal)):
    return service.rules_config_for(_member_ws(db, workspace_id, p))


@router.put("/{workspace_id}/billing-split")
def set_split(workspace_id: str, body: SplitIn, db: Session = Depends(get_db), p: Principal = Depends(require_human)):
    ws = _member_ws(db, workspace_id, p)
    return service.set_split(db, ws, p.user_id, body.model_dump(exclude_none=True))


@router.get("/{workspace_id}/shares")
def shares(workspace_id: str, db: Session = Depends(get_db), p: Principal = Depends(get_principal)):
    ws = _member_ws(db, workspace_id, p)
    return {"currency": ws.currency, "monthly_price_minor": ws.monthly_price_minor,
            "shares": service.member_shares(db, ws), "wallet_id": ws.wallet_id}


@router.put("/{workspace_id}/shamir")
def set_shamir(workspace_id: str, body: ShamirIn, db: Session = Depends(get_db), p: Principal = Depends(require_human)):
    ws = _member_ws(db, workspace_id, p)
    return {"policy": service.set_shamir_policy(db, ws, p.user_id, body.k, body.n),
            "note": "Split the recovery secret on your own devices; Agora never sees the secret or the shares."}


@router.post("/{workspace_id}/export", status_code=202, dependencies=[Depends(exports_open)])
def export(workspace_id: str, db: Session = Depends(get_db), p: Principal = Depends(get_principal)):
    req = service.request_export(db, _member_ws(db, workspace_id, p), p.user_id)
    return {"export_request_id": req.id, "status": req.status}


@router.post("/{workspace_id}/resume")
def resume(workspace_id: str, db: Session = Depends(get_db), p: Principal = Depends(require_human)):
    ws = _member_ws(db, workspace_id, p)
    groups.require_group_admin(db, ws.group_id, p.user_id)
    ok = lifecycle.resume(db, ws, datetime.now(UTC), p.user_id)
    return {"resumed": ok, "state": ws.state}


@router.post("/{workspace_id}/retry")
def retry(workspace_id: str, db: Session = Depends(get_db), p: Principal = Depends(require_human)):
    """After `failed`: try again (the already-paid period is reused, not charged twice)."""
    ws = _member_ws(db, workspace_id, p)
    groups.require_group_admin(db, ws.group_id, p.user_id)
    lifecycle.transition(db, ws, "awaiting_funds", "retry", p.user_id)
    lifecycle.try_fund_and_start(db, ws, datetime.now(UTC))
    return service.workspace_dict(db, ws)


@router.post("/{workspace_id}/end")
def end(workspace_id: str, db: Session = Depends(get_db), p: Principal = Depends(require_human)):
    return service.request_end(db, _member_ws(db, workspace_id, p), p.user_id)


@router.post("/{workspace_id}/end/confirm")
def end_confirm(workspace_id: str, body: ConfirmIn, db: Session = Depends(get_db),
                p: Principal = Depends(require_human)):
    ws = _member_ws(db, workspace_id, p)
    service.confirm_end(db, ws, p.user_id, body.confirm)
    return {"state": ws.state}


# ---- staff ---------------------------------------------------------------------------------------------

@router.get("/admin/operator-tasks")
def operator_tasks(db: Session = Depends(get_db), p: Principal = Depends(require_admin)):
    rows = db.execute(select(OperatorTask).where(OperatorTask.status == "pending")).scalars().all()
    return staffaudit.audited(db, p, "workspaces.operator_tasks_view", {"tasks": [
        {"id": t.id, "workspace_id": t.workspace_id, "action": t.action, "details": t.details} for t in rows]}, ("operator_tasks", None))


@router.post("/admin/operator-tasks/{task_id}/complete")
def complete_task(task_id: str, body: TaskDoneIn, db: Session = Depends(get_db), p: Principal = Depends(require_admin)):
    t = service.complete_task(db, task_id, p.user_id, body.model_dump(exclude_none=True))
    staffaudit.record(db, p, "workspaces.operator_task_complete", [], ("operator_task", task_id))
    return {"id": t.id, "status": t.status}


@router.post("/admin/tick")
def run_tick(db: Session = Depends(get_db), p: Principal = Depends(require_admin)):
    return {"processed": lifecycle.tick(db)}


from .own_routes import router as _own_router

router.include_router(_own_router)

from .fair_routes import router as _fair_router

router.include_router(_fair_router)

from .storage_routes import router as _storage_router

router.include_router(_storage_router)
