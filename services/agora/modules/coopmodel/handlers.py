from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from agora.core.events import subscribe

from . import api, service


def _register() -> None:
    try:
        from agora.modules.governance.service import register_action
    except Exception:  # noqa: BLE001
        return
    register_action("coopmodel_admit_member", service.h_admit_member)
    register_action("coopmodel_start_round", service.h_start_round)
    register_action("coopmodel_release_model", service.h_release_model)
    register_action("coopmodel_license_outsider", service.h_license_outsider)
    register_action("coopmodel_distribute_revenue", service.h_distribute_revenue)


_register()


@subscribe("user.deleted")
def on_user_deleted(db: Session, payload: dict[str, Any]) -> None:
    uid = payload.get("user_id")
    if uid:
        api.delete_user_data(db, uid)
