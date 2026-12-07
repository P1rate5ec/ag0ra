"""Thin port to Neutral Ground (`neutralground.api`). Falls back to an in-memory fake if that module is missing."""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from agora.core.ids import new_id


class _FakeGround:
    def __init__(self) -> None:
        self.exports: dict[str, set[str]] = {}

    def open_session(self, db, a, b, opened_by, purpose, meta=None):
        return {"session_id": new_id("fng"), "status": "proposed"}

    def accept_session(self, db, sid, user_id):
        return {"session_id": sid, "status": "open"}

    def submit_manifest(self, db, sid, group_id, user_id, items):
        return {"session_id": sid}

    def request_export(self, db, sid, by, name, sha, summary):
        eid = new_id("fex")
        self.exports[eid] = set()
        return {"export_id": eid, "status": "pending"}

    def sign_export(self, db, eid, user_id):
        self.exports.setdefault(eid, set()).add(user_id)
        return {"export_id": eid, "status": "released" if len(self.exports[eid]) >= 2 else "pending"}

    def export_is_released(self, db, eid):
        return len(self.exports.get(eid, ())) >= 2

    def wipe(self, db, sid, user_id):
        return {"session_id": sid, "status": "wiped"}


_fake = _FakeGround()


def ng() -> Any:
    try:
        from agora.modules.neutralground import api as ng_api
    except ImportError:
        return _fake
    return ng_api


def call(db: Session, fn: str, *args: Any) -> dict:
    return getattr(ng(), fn)(db, *args)
