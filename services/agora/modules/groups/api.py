"""Functions other modules may call."""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from agora.core import groups as core

from . import service


def group_info(db: Session, group_id: str, viewer_id: str | None = None) -> dict[str, Any]:
    return service.describe(db, core.get_group(db, group_id), viewer_id)


def members_with_names(db: Session, group_id: str) -> list[dict[str, Any]]:
    return service.list_members(db, group_id)


def max_members(db: Session, group_id: str) -> int:
    return service.max_members(core.get_group(db, group_id))
