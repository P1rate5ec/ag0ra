"""Traveling Analysis control plane: sealed package -> owner review -> run -> enforce -> owner release."""
from __future__ import annotations

import hashlib
import inspect
import re
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.groups import get_group, member_ids, membership
from agora.core.ids import utcnow
from agora.core.models import User
from agora.core.notify import notify

from . import policy, store
from .models import AnalysisAudit, AnalysisPackage, AnalysisResult
from .runner import RunFailed, get_runner

HEX64 = re.compile(r"^[0-9a-f]{64}$")


def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return (dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt).isoformat()  # noqa: UP017


def audit(db: Session, pkg_id: str, actor: str, action: str, data: dict | None = None) -> None:
    db.add(AnalysisAudit(package_id=pkg_id, actor_id=actor, action=action, data=data or {}))
    db.flush()


def _human(db: Session, user_id: str) -> None:
    u = db.get(User, user_id)
    if u is None or u.is_agent:
        raise Forbidden("AI agents cannot do this; a human must approve")


def _owner_admin(db: Session, p: AnalysisPackage, user_id: str) -> None:
    m = membership(db, p.owner_group_id, user_id)
    if m is None:
        raise NotFound("package not found") if user_id != p.requester_id else Forbidden("data owner admins only")
    if m.role != "admin":
        raise Forbidden("data owner admins only")
    _human(db, user_id)


def role_of(db: Session, p: AnalysisPackage, user_id: str) -> str:
    if membership(db, p.owner_group_id, user_id) is not None:
        return "owner"
    if user_id == p.requester_id:
        return "requester"
    raise NotFound("package not found")


def get_package(db: Session, pkg_id: str) -> AnalysisPackage:
    p = db.get(AnalysisPackage, pkg_id)
    if p is None:
        raise NotFound("package not found")
    return p


def _notify_owner_admins(db: Session, group_id: str, kind: str, title: str, data: dict) -> None:
    for uid in member_ids(db, group_id, humans_only=True):
        m = membership(db, group_id, uid)
        if m and m.role == "admin":
            notify(db, uid, kind, title, "", data)


def submit(db: Session, requester_id: str, owner_group_id: str, title: str, code_sha256: str, manifest: dict,
           data_ref: str = "", description: str = "") -> AnalysisPackage:
    _human(db, requester_id)
    get_group(db, owner_group_id)
    if membership(db, owner_group_id, requester_id) is not None:
        raise BadRequest("use your own workspace for your own data; this is for another group's data")
    sha = code_sha256.lower()
    if not HEX64.match(sha):
        raise BadRequest("code_sha256 must be 64 hex characters")
    norm, problems = policy.validate_manifest(manifest or {})
    if problems:
        raise HTTPException(status_code=400, detail={"error": "manifest rejected", "problems": problems})
    p = AnalysisPackage(requester_id=requester_id, owner_group_id=owner_group_id, title=title[:200],
                        description=description[:4000], data_ref=data_ref[:200], code_sha256=sha, manifest=norm)
    db.add(p)
    db.flush()
    try:
        from agora.modules.seal import api as seal_api

        p.seal_id = seal_api.seal_hash(db, requester_id, sha, "travelinganalysis.package",
                                       {"package_id": p.id, "manifest": norm})["seal_id"]
    except ImportError:  # pragma: no cover
        pass
    audit(db, p.id, requester_id, "submitted", {"code_sha256": sha, "seal_id": p.seal_id})
    _notify_owner_admins(db, owner_group_id, "travelinganalysis.submitted", "An analysis wants to run on your data",
                         {"package_id": p.id})
    events.publish(db, "travelinganalysis.submitted", {"package_id": p.id, "owner_group_id": owner_group_id})
    return p


def review(db: Session, pkg_id: str, user_id: str, approve: bool, note: str = "", min_count: int | None = None
           ) -> AnalysisPackage:
    p = get_package(db, pkg_id)
    _owner_admin(db, p, user_id)
    if p.status != "submitted":
        raise Conflict(f"package is {p.status}")
    if min_count is not None:
        if min_count < policy.min_count_floor():
            raise BadRequest(f"min_count cannot be below {policy.min_count_floor()}")
        p.min_count = min_count
    p.status = "approved" if approve else "rejected"
    p.reviewed_by, p.review_note, p.reviewed_at = user_id, note[:2000], utcnow()
    audit(db, p.id, user_id, "approved" if approve else "rejected", {"min_count": p.min_count})
    notify(db, p.requester_id, "travelinganalysis.reviewed", f"Your analysis was {p.status}", "", {"package_id": p.id})
    return p


def upload_archive(db: Session, pkg_id: str, user_id: str, data: bytes) -> dict:
    """The requester sends the code archive (tar.gz) to the data owner's machine; it must hash to the sealed
    code_sha256. Stand-in: stored on the Agora host outside the database (`store.py`)."""
    p = get_package(db, pkg_id)
    if role_of(db, p, user_id) != "requester":
        raise Forbidden("only the requester uploads the sealed archive")
    _human(db, user_id)
    if p.status not in ("submitted", "approved"):
        raise Conflict(f"package is {p.status}")
    try:
        info = store.save_archive(p.id, data, p.code_sha256)
    except store.StoreError as exc:
        raise BadRequest(str(exc)) from exc
    audit(db, p.id, user_id, "archive_uploaded", info)
    return {"package_id": p.id, **info}


def _takes_session(runner: object) -> bool:
    try:
        return "session" in inspect.signature(runner.run).parameters  # type: ignore[attr-defined]
    except (TypeError, ValueError, AttributeError):
        return False


def run(db: Session, pkg_id: str, user_id: str) -> AnalysisResult:
    p = get_package(db, pkg_id)
    _owner_admin(db, p, user_id)
    if p.status != "approved":
        raise Conflict(f"package is {p.status}")
    r = get_runner()
    try:
        # Ground runners take `session`: the "execution" kill-switch check then reuses this transaction
        extra = {"session": db} if _takes_session(r) else {}
        table = r.run(p.id, p.code_sha256, p.manifest, p.data_ref, owner_group_id=p.owner_group_id, **extra)
    except HTTPException:  # operator kill switch (503): refuse, record nothing
        raise
    except RunFailed as exc:  # our own reason strings; never the job's output
        table = {"columns": None, "rows": None, "evidence": {**exc.evidence, "error": str(exc)}}
    except store.StoreError as exc:
        table = {"columns": None, "rows": None, "evidence": {"runner": r.name, "error": str(exc)}}
    except Exception as exc:  # noqa: BLE001
        table = {"columns": None, "rows": None, "evidence": {"error": type(exc).__name__}}
    cols, rows, suppressed, violations = policy.enforce(p.manifest, p.min_count, table)
    res = AnalysisResult(package_id=p.id, columns=cols, rows=rows, suppressed_cells=suppressed,
                         violations=violations, runner=r.name, run_evidence=table.get("evidence") or {},
                         status="blocked" if violations else "pending")
    db.add(res)
    p.status = "approved" if violations else "ran"  # a blocked run can be fixed and re-run
    db.flush()
    audit(db, p.id, user_id, "ran", {"result_id": res.id, "status": res.status, "suppressed": suppressed,
                                     "violations": violations})
    return res


def decide_result(db: Session, result_id: str, user_id: str, release: bool) -> AnalysisResult:
    res = db.get(AnalysisResult, result_id)
    if res is None:
        raise NotFound("result not found")
    p = get_package(db, res.package_id)
    _owner_admin(db, p, user_id)
    if res.status != "pending":
        raise Conflict(f"result is {res.status}")
    res.decided_by, res.decided_at = user_id, utcnow()
    if not release:
        res.status, res.rows = "rejected", None
        p.status = "result_rejected"
        audit(db, p.id, user_id, "result_rejected", {"result_id": res.id})
        notify(db, p.requester_id, "travelinganalysis.result_rejected", "The data owner did not release the result",
               "", {"package_id": p.id})
        return res
    payload = policy.canonical(res.columns, res.rows or [])
    res.sha256 = hashlib.sha256(payload).hexdigest()
    try:
        from agora.modules.seal import api as seal_api

        res.seal_id = seal_api.seal_payload(db, user_id, payload, "travelinganalysis.result",
                                            {"package_id": p.id, "result_id": res.id})["seal_id"]
    except ImportError:  # pragma: no cover
        pass
    res.status = "released"
    p.status = "released"
    audit(db, p.id, user_id, "result_released", {"result_id": res.id, "sha256": res.sha256, "seal_id": res.seal_id})
    notify(db, p.requester_id, "travelinganalysis.released", "Your analysis result is ready", "", {"package_id": p.id})
    events.publish(db, "travelinganalysis.released", {"package_id": p.id, "result_id": res.id, "seal_id": res.seal_id})
    db.flush()
    return res


def results_of(db: Session, p: AnalysisPackage) -> list[AnalysisResult]:
    return list(db.execute(select(AnalysisResult).where(AnalysisResult.package_id == p.id)
                           .order_by(AnalysisResult.created_at)).scalars())


def result_dict(res: AnalysisResult, viewer_role: str) -> dict:
    visible = viewer_role == "owner" or res.status == "released"
    return {"result_id": res.id, "status": res.status, "columns": res.columns,
            "rows": res.rows if visible else None, "suppressed_cells": res.suppressed_cells,
            "violations": res.violations if viewer_role == "owner" else ([] if not res.violations else ["blocked"]),
            "sha256": res.sha256, "seal_id": res.seal_id, "decided_at": iso(res.decided_at)}


def package_dict(db: Session, p: AnalysisPackage, viewer_role: str) -> dict:
    return {"package_id": p.id, "requester_id": p.requester_id, "owner_group_id": p.owner_group_id, "title": p.title,
            "description": p.description, "data_ref": p.data_ref, "code_sha256": p.code_sha256,
            "manifest": p.manifest, "seal_id": p.seal_id, "status": p.status, "min_count": p.min_count,
            "review_note": p.review_note, "reviewed_at": iso(p.reviewed_at), "created_at": iso(p.created_at),
            "results": [result_dict(r, viewer_role) for r in results_of(db, p)], "viewer_role": viewer_role,
            "archive_uploaded": store.has_archive(p.id)}
