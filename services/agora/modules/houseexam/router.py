from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human
from agora.core.db import get_db
from agora.core.errors import NotFound
from agora.core.groups import require_group_admin

from . import service
from .models import ExamItem, ExamRun

router = APIRouter(prefix="/houseexam", tags=["houseexam"])
DB = Annotated[Session, Depends(get_db)]
Me = Annotated[Principal, Depends(get_principal)]
Human = Annotated[Principal, Depends(require_human)]


class ExamIn(BaseModel):
    group_id: str
    title: str = Field(min_length=1, max_length=200)
    approved_providers: list[str] = Field(default_factory=lambda: ["fake"])
    store: Literal["local", "group_server"] = "local"


class ProvidersIn(BaseModel):
    approved_providers: list[str]


class ItemIn(BaseModel):
    question: str = Field(min_length=1, max_length=8000)
    reference: str = Field(min_length=1, max_length=4000)
    rubric: str = ""
    kind: str = "rubric"
    tolerance: float = 0.0
    relative: bool = False


class KeepIn(BaseModel):
    question: str = Field(min_length=1, max_length=8000)
    answer: str = Field(default="", max_length=8000)
    correct: bool
    correction: str = Field(default="", max_length=8000)


class DraftIn(BaseModel):
    material: list[dict] = Field(min_length=1, max_length=20)  # [{kind, text}]


class ReviewIn(BaseModel):
    approve: bool
    edits: dict | None = None


class EndpointIn(BaseModel):
    label: str
    api_style: str
    base_url: str
    model: str
    secret_env: str = ""


class RunIn(BaseModel):
    provider: str
    consent_providers: list[str]
    model_label: str = ""


@router.post("/exams")
def create_exam(body: ExamIn, db: DB, me: Human) -> dict:
    return service.exam_dict(service.create_exam(db, body.group_id, me.user_id, body.title, body.approved_providers,
                                                    store_kind=body.store))


@router.get("/exams/{exam_id}")
def get_exam(exam_id: str, db: DB, me: Me) -> dict:
    return service.exam_dict(service.get_exam(db, exam_id, me.user_id))


@router.put("/exams/{exam_id}/providers")
def set_providers(exam_id: str, body: ProvidersIn, db: DB, me: Human) -> dict:
    exam = service.get_exam(db, exam_id, me.user_id)
    require_group_admin(db, exam.group_id, me.user_id)
    exam.approved_providers = list(dict.fromkeys(body.approved_providers))
    return service.exam_dict(exam)


@router.post("/exams/{exam_id}/items")
def add_item(exam_id: str, body: ItemIn, db: DB, me: Me) -> dict:
    exam = service.get_exam(db, exam_id, me.user_id)
    return service.item_dict(db, exam, service.add_item(db, exam, me.user_id, body.model_dump(),
                                                        drafted_by_ai=me.is_agent))


@router.post("/exams/{exam_id}/keep")
def keep_as_test(exam_id: str, body: KeepIn, db: DB, me: Human) -> dict:
    exam = service.get_exam(db, exam_id, me.user_id)
    return service.item_dict(db, exam, service.keep_as_test(db, exam, me.user_id, body.question, body.answer,
                                                            body.correct, body.correction))


@router.post("/exams/{exam_id}/draft")
def draft(exam_id: str, body: DraftIn, db: DB, me: Me) -> list[dict]:
    exam = service.get_exam(db, exam_id, me.user_id)
    return [service.item_dict(db, exam, it) for it in service.draft_items(db, exam, me.user_id, body.material)]


@router.get("/exams/{exam_id}/items")
def list_items(exam_id: str, db: DB, me: Me) -> list[dict]:
    exam = service.get_exam(db, exam_id, me.user_id)
    rows = db.execute(select(ExamItem).where(ExamItem.exam_id == exam.id).order_by(ExamItem.created_at)).scalars()
    return [service.item_dict(db, exam, it) for it in rows]


@router.post("/exams/{exam_id}/items/{item_id}/review")
def review(exam_id: str, item_id: str, body: ReviewIn, db: DB, me: Human) -> dict:
    exam = service.get_exam(db, exam_id, me.user_id)
    return service.item_dict(db, exam, service.review_item(db, exam, item_id, me.user_id, body.approve, body.edits))


@router.post("/exams/{exam_id}/items/{item_id}/retire")
def retire(exam_id: str, item_id: str, db: DB, me: Human) -> dict:
    exam = service.get_exam(db, exam_id, me.user_id)
    return service.item_dict(db, exam, service.retire_item(db, exam, item_id), with_content=False)


@router.post("/exams/{exam_id}/endpoints")
def add_endpoint(exam_id: str, body: EndpointIn, db: DB, me: Human) -> dict:
    exam = service.get_exam(db, exam_id, me.user_id)
    require_group_admin(db, exam.group_id, me.user_id)
    ep = service.add_endpoint(db, exam, me.user_id, body.label, body.api_style, body.base_url, body.model, body.secret_env)
    return {"id": ep.id, "provider": f"endpoint:{ep.id}", "label": ep.label, "model": ep.model}


@router.post("/exams/{exam_id}/runs")
def run(exam_id: str, body: RunIn, db: DB, me: Human) -> dict:
    exam = service.get_exam(db, exam_id, me.user_id)
    return service.run_dict(service.run_exam(db, exam, me.user_id, body.provider, body.consent_providers, body.model_label))


class IngestIn(BaseModel):
    model_label: str = Field(min_length=1, max_length=200)
    endpoint_note: str = ""
    canary_leak: bool = False
    results: list[dict] = Field(min_length=1, max_length=5000)


@router.get("/exams/{exam_id}/runner-bundle")
def runner_bundle(exam_id: str, db: DB, me: Human) -> dict:
    """For infra/exam-runner: approved items and canary. Download only onto the group's own server."""
    return service.export_for_runner(db, service.get_exam(db, exam_id, me.user_id))


@router.post("/exams/{exam_id}/runner-results")
def runner_results(exam_id: str, body: IngestIn, db: DB, me: Human) -> dict:
    exam = service.get_exam(db, exam_id, me.user_id)
    return service.run_dict(service.ingest_runner_results(db, exam, me.user_id, body.model_label, body.endpoint_note,
                                                          body.results, body.canary_leak))


@router.get("/exams/{exam_id}/runs")
def runs(exam_id: str, db: DB, me: Me) -> list[dict]:
    exam = service.get_exam(db, exam_id, me.user_id)
    rows = db.execute(select(ExamRun).where(ExamRun.exam_id == exam.id).order_by(ExamRun.created_at)).scalars()
    return [service.run_dict(r) for r in rows]


@router.get("/exams/{exam_id}/compare")
def compare(exam_id: str, current: str, candidate: str, db: DB, me: Me) -> dict:
    exam = service.get_exam(db, exam_id, me.user_id)
    if not current or not candidate:
        raise NotFound("runs required")
    return service.compare(db, exam, current, candidate)
