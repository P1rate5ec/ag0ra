"""Functions other modules may call."""
from __future__ import annotations

from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import service
from .models import NMReport, NMResult

FakeRunner = service.FakeRunner
AgentRunner = service.AgentRunner


def run_test(db: Session, user_id: str, group_id: str, test_id: str, runner: service.AgentRunner) -> dict[str, Any]:
    """Run a released test against `runner` (a houseexam ModelRunner works: it has `answer(question)`). Records pass/fail only."""
    return service.run_test(db, user_id, group_id, test_id, runner)


def evaluate(test: dict[str, Any], output: str) -> bool:
    return service.evaluate(test, output)


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    cols = lambda m: [c.name for c in m.__table__.columns]
    return {"reports": [{c: getattr(r, c) for c in cols(NMReport)} for r in db.execute(
                select(NMReport).where(NMReport.filed_by == user_id)).scalars()],
            "results": [{c: getattr(r, c) for c in cols(NMResult)} for r in db.execute(
                select(NMResult).where(NMResult.reported_by == user_id)).scalars()]}


def delete_user_data(db: Session, user_id: str) -> None:
    ids = list(db.execute(select(NMReport.id).where(NMReport.filed_by == user_id)).scalars())
    if ids:
        db.execute(delete(NMResult).where(NMResult.report_id.in_(ids)))
        db.execute(delete(NMReport).where(NMReport.id.in_(ids)))
    db.execute(delete(NMResult).where(NMResult.reported_by == user_id))
    db.flush()
