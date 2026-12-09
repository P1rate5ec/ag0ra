"""Startup wiring: register vote actions with governance if it is installed (lazy; optional)."""
from __future__ import annotations

import logging

log = logging.getLogger("agora.workspaces")


from . import lifecycle as _lifecycle  # noqa: F401  (registers the workspaces.create_instance side effect)


def _register() -> None:
    try:
        from agora.modules.governance import api as gov

        from .service import register_governance_actions

        register_governance_actions(gov)
    except Exception:  # noqa: BLE001 - governance missing: rule changes fall back to admins
        log.info("governance not available; workspace rules are changed by group admins")


_register()


from agora.core.events import subscribe


@subscribe("group.member_left")
def _member_left(db, payload: dict) -> None:
    """A member left: expire every mesh device they had in this group (keys and nodes)."""
    from . import ownserver

    ownserver.on_member_left(db, payload["group_id"], payload["user_id"])


@subscribe("workspaces.state_changed")
def _ended(db, payload: dict) -> None:
    """Workspace ended (wiped): remove its storage bucket and every object in it."""
    if payload.get("to") != "ended":
        return
    from .storage import StorageError, get_storage

    try:
        n = get_storage().destroy(payload["workspace_id"])
        log.info("workspace %s ended: storage removed (%d objects)", payload["workspace_id"], n)
    except StorageError:
        log.exception("could not remove storage of ended workspace %s; remove bucket by hand", payload["workspace_id"])
