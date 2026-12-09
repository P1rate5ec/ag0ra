"""Erasure receipts and staff routes for erasure and age-check corrections. router.py adds them with `register`."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.auth import Principal, require_admin, require_moderator
from agora.core.db import get_db
from agora.core.errors import NotFound
from agora.core.models import User
from agora.modules.staffaudit import api as staffaudit

from . import agegate, erasure, remote
from .models import AccountErasure

DB = Depends(get_db)
MOD = Depends(require_moderator)
ADMIN = Depends(require_admin)


class ResetBody(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


def erasure_receipt(erasure_id: str, db: Session = DB) -> dict[str, Any]:
    """The member's deletion receipt. No sign-in (the account is gone): the id is an unguessable token given only in
    the DELETE response, and the answer holds step names and statuses only, no personal data."""
    er = erasure.get(db, erasure_id)
    if er is None:
        raise NotFound("no such erasure")
    return erasure.describe(db, er)


def list_erasures(status: str = "in_progress", limit: int = 100, _: Principal = MOD,
                  db: Session = DB) -> list[dict[str, Any]]:
    q = select(AccountErasure).order_by(AccountErasure.created_at.desc()).limit(max(1, min(limit, 500)))
    if status != "all":
        q = q.where(AccountErasure.status == status)
    return [erasure.describe(db, er, staff=True) for er in db.scalars(q)]


def retry_erasure(erasure_id: str, p: Principal = ADMIN, db: Session = DB) -> dict[str, Any]:
    er = erasure.get(db, erasure_id)
    if er is None:
        raise NotFound("no such erasure")
    erasure.retry(db, er)
    staffaudit.record(db, p, "account.erasure_retry", [er.user_id], ("user", er.user_id))
    return erasure.describe(db, er, staff=True)


def engine_status(user_id: str, _: Principal = MOD, db: Session = DB) -> dict[str, Any]:
    """Whether the chat and feed engines match the account's status (ban, suspend, deactivate, reactivate)."""
    if db.get(User, user_id) is None:
        raise NotFound("user not found")
    return remote.status(db, user_id)


def resync_engines(user_id: str, p: Principal = ADMIN, db: Session = DB) -> dict[str, Any]:
    """Manual replay: queue fresh convergence of both engines to the account's current status."""
    user = db.get(User, user_id)
    if user is None:
        raise NotFound("user not found")
    remote.sync(db, user)
    staffaudit.record(db, p, "account.engine_resync", [user_id], ("user", user_id))
    return remote.status(db, user_id)


def reset_age_check(user_id: str, body: ResetBody, p: Principal = MOD, db: Session = DB) -> dict[str, Any]:
    """Staff correction for a genuine typo at the age check (the member contacted support). Clears both flags and any
    refusal marker; the member then enters their date once more. Grants nothing by itself; audited."""
    if user_id == p.user_id:
        raise HTTPException(403, "staff cannot reset their own age check")
    user = db.get(User, user_id)
    if user is None or user.status == "deleted":
        raise NotFound("user not found")
    out = agegate.staff_reset(db, user)
    staffaudit.record(db, p, "account.age_check_reset", [user_id], ("user", user_id), body.reason)
    return out


def register(router: APIRouter) -> None:
    router.add_api_route("/erasures/{erasure_id}", erasure_receipt, methods=["GET"])
    router.add_api_route("/admin/erasures", list_erasures, methods=["GET"])
    router.add_api_route("/admin/erasures/{erasure_id}/retry", retry_erasure, methods=["POST"])
    router.add_api_route("/admin/users/{user_id}/engines", engine_status, methods=["GET"])
    router.add_api_route("/admin/users/{user_id}/engines/resync", resync_engines, methods=["POST"])
    router.add_api_route("/admin/users/{user_id}/age-check/reset", reset_age_check, methods=["POST"])
