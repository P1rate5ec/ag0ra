"""Register the governance action that applies a split-plan change once the group votes it through."""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import Session

from . import inbox, splits  # noqa: F401  (inbox registers the payments.reconcile_checkout side effect)

log = logging.getLogger("agora.payments")
GOV_ACTION = "payments_split_plan"


def apply_plan_proposal(db: Session, proposal: dict[str, Any]) -> dict[str, Any] | None:
    data = proposal.get("payload") or {}
    if data.get("action") == "create":
        plan = splits.create_plan(db, proposal["group_id"], proposal.get("proposer_id") or "governance", **(data.get("plan") or {}))
        return {"plan_id": plan.id}
    if data.get("action") == "update":
        p = splits.get_plan(db, data["plan_id"])
        if p.group_id != proposal.get("group_id"):
            return {"error": "plan belongs to another group"}
        splits.update_plan(db, p, data.get("changes") or {})
        return {"plan_id": p.id}
    return None


def _register() -> None:
    try:
        from agora.modules.governance import api as gov
    except ImportError:
        return
    try:
        gov.register_action(GOV_ACTION, apply_plan_proposal)
    except AttributeError:
        log.warning("governance.api.register_action missing; plan votes disabled")


_register()
