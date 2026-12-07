"""Functions other modules may call. See README.md."""
from __future__ import annotations

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from . import grading
from .models import Exam, ExamItem, ExamRun
from .runners import BuiltinTierRunner, EndpointRunner, FakeRunner, ModelRunner  # noqa: F401 - re-export

bootstrap_ci = grading.bootstrap_ci


def get_run(db: Session, run_id: str) -> dict | None:
    """Score summary of a run (no item content). Caller checks the viewer may see the group's results."""
    from .service import run_dict

    r = db.get(ExamRun, run_id)
    if r is None:
        return None
    exam = db.get(Exam, r.exam_id)
    return {**run_dict(r), "group_id": exam.group_id if exam else None}


def run_passes(db: Session, run_id: str, threshold: float) -> bool:
    r = db.get(ExamRun, run_id)
    return bool(r) and r.score >= threshold  # type: ignore[union-attr]


def runs_for_group(db: Session, group_id: str) -> list[dict]:
    exams = [e.id for e in db.execute(select(Exam).where(Exam.group_id == group_id)).scalars()]
    if not exams:
        return []
    rows = db.execute(select(ExamRun).where(ExamRun.exam_id.in_(exams))).scalars()
    return [get_run(db, r.id) for r in rows]  # type: ignore[misc]


def export_user_data(db: Session, user_id: str) -> dict:
    items = db.execute(select(ExamItem).where(or_(ExamItem.created_by == user_id, ExamItem.approved_by == user_id))).scalars()
    runs = db.execute(select(ExamRun).where(ExamRun.consent_by == user_id)).scalars()
    exams = db.execute(select(Exam).where(Exam.created_by == user_id)).scalars()
    return {
        "exams_created": [{"id": e.id, "group_id": e.group_id, "title": e.title} for e in exams],
        "items": [{"id": i.id, "exam_id": i.exam_id, "status": i.status, "you_created": i.created_by == user_id,
                   "you_approved": i.approved_by == user_id} for i in items],
        "runs_consented": [{"id": r.id, "exam_id": r.exam_id, "provider": r.provider, "score": r.score} for r in runs],
    }


def delete_user_data(db: Session, user_id: str) -> None:
    """Exams belong to the group; the deleted user's name is removed from authorship fields."""
    db.execute(update(Exam).where(Exam.created_by == user_id).values(created_by="deleted"))
    db.execute(update(ExamItem).where(ExamItem.created_by == user_id).values(created_by="deleted"))
    db.execute(update(ExamItem).where(ExamItem.approved_by == user_id).values(approved_by="deleted"))
    db.execute(update(ExamRun).where(ExamRun.consent_by == user_id).values(consent_by="deleted"))
