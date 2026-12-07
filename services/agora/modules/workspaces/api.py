"""Functions other modules may call."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import lifecycle, service
from .models import ExportRequest, Workspace, WorkspaceEvent, WorkspaceKey


def workspace_for_group(db: Session, group_id: str) -> dict | None:
    """The group's live (not ended) workspace as a dict, or None. Caller checks membership."""
    ws = service.live_workspace_for_group(db, group_id)
    return service.workspace_dict(db, ws) if ws else None


def tick(db: Session, now: datetime | None = None) -> int:
    """Billing + lifecycle job; call from the scheduler (e.g. hourly)."""
    return lifecycle.tick(db, now)


def export_user_data(db: Session, user_id: str) -> dict:
    """What Agora holds about this user for workspaces (never workspace contents: Agora cannot read them)."""
    ks = db.execute(select(WorkspaceKey).where(WorkspaceKey.user_id == user_id)).scalars().all()
    exports = db.execute(select(ExportRequest).where(ExportRequest.user_id == user_id)).scalars().all()
    evs = db.execute(select(WorkspaceEvent).where(WorkspaceEvent.actor_id == user_id)).scalars().all()
    return {
        "public_keys": [{"workspace_id": k.workspace_id, "fingerprint": k.fingerprint,
                         "age_recipient": k.age_recipient} for k in ks],
        "export_requests": [{"workspace_id": e.workspace_id, "status": e.status,
                             "created_at": e.created_at.isoformat()} for e in exports],
        "actions": [{"workspace_id": e.workspace_id, "action": e.action, "at": e.created_at.isoformat()}
                    for e in evs],
        "note": "Workspace files live on the group's own server; export them there.",
    }


# ---- workspace object storage (see storage.py) ----------------------------------------------------------------
# Raises LookupError when the group has no live workspace (or the workspace is another group's), and
# `storage.StorageError` (a RuntimeError) / `storage.QuotaExceeded` for storage failures.

def _group_ws(db: Session, group_id: str, workspace_id: str | None = None) -> str:
    if workspace_id is None:
        ws = service.live_workspace_for_group(db, group_id)
    else:
        ws = db.get(Workspace, workspace_id)
    if ws is None or ws.group_id != group_id or ws.state not in lifecycle.LIVE_STATES:
        raise LookupError("group has no live workspace storage")
    return ws.id


def storage_put(db: Session, group_id: str, key: str, data: bytes,
                content_type: str = "application/octet-stream") -> dict:
    """Store bytes in the group's live workspace bucket. Returns {workspace_id, bucket, key, size, etag}."""
    from .storage import get_storage

    wid = _group_ws(db, group_id)
    return {"workspace_id": wid, **get_storage().put(wid, key, data, content_type)}


def storage_get(db: Session, group_id: str, workspace_id: str, key: str) -> bytes:
    from .storage import get_storage

    return get_storage().get(_group_ws(db, group_id, workspace_id), key)


def storage_delete(db: Session, group_id: str, workspace_id: str, key: str) -> None:
    from .storage import get_storage

    get_storage().delete(_group_ws(db, group_id, workspace_id), key)
