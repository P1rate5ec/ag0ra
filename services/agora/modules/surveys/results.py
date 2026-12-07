"""Aggregate-only results and research exports.

Re-identification guards:
- Nothing numeric until at least `min_k` counted answers.
- Agora surveys release in batches of BATCH answers (the first floor(n/BATCH)*BATCH by arrival), so an owner who
  checks after every new answer cannot difference two snapshots to read one person's answers.
- Group polls show results only after the poll closes (members know who is in the room).
- Small cells: an option chosen by 1..SMALL_CELL-1 people shows as "fewer than SMALL_CELL", not a number.
- Numbers: mean, median and quartiles only; never min, max or single values.
- Raw rows: only after close, only if respondents were told (`raw_export`), shuffled, no ids or times.
"""
from __future__ import annotations

import csv
import io
import json
import random
import statistics
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.errors import Conflict

from . import service as svc
from .models import Survey, SurveyResponse

BATCH = 5
SMALL_CELL = 3


def _rows(db: Session, s: Survey) -> list[SurveyResponse]:
    return list(db.execute(select(SurveyResponse).where(
        SurveyResponse.survey_id == s.id, SurveyResponse.excluded.is_(False)).order_by(SurveyResponse.seq)).scalars())


def _released(s: Survey, n: int) -> int:
    if s.audience == "group":
        return n if s.status == "closed" else 0
    return n if s.status == "closed" and n >= s.min_k else (n // BATCH) * BATCH


def _cell(c: int) -> dict:
    return {"count": c} if c == 0 or c >= SMALL_CELL else {"count": None, "label": f"fewer than {SMALL_CELL}"}


def _summarise(q: dict, values: list[Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"id": q["id"], "type": q["type"], "text": q["text"], "answered": len(values)}
    if q["type"] in ("single", "multi", "attention"):
        counts = dict.fromkeys(q["options"], 0)
        for v in values:
            for x in (v if isinstance(v, list) else [v]):
                if x in counts:
                    counts[x] += 1
        out["options"] = [{"option": k, **_cell(c)} for k, c in counts.items()]
    elif q["type"] == "scale":
        counts = dict.fromkeys(range(q["min"], q["max"] + 1), 0)
        for v in values:
            counts[v] = counts.get(v, 0) + 1
        out["options"] = [{"option": k, **_cell(c)} for k, c in counts.items()]
        out["mean"] = round(statistics.fmean(values), 2) if values else None
        out["median"] = statistics.median(values) if values else None
    elif q["type"] == "number":
        if len(values) >= SMALL_CELL:
            qs = statistics.quantiles(values, n=4) if len(values) >= 4 else [None, statistics.median(values), None]
            out.update(mean=round(statistics.fmean(values), 3), median=statistics.median(values),
                       q1=qs[0], q3=qs[2])
    else:  # text: shuffled, unattributed
        texts = [v for v in values if v]
        random.SystemRandom().shuffle(texts)
        out["answers"] = texts
    return out


def results(db: Session, survey_id: str, owner_id: str) -> dict[str, Any]:
    s = svc.owned(db, survey_id, owner_id)
    rows = _rows(db, s)
    release = _released(s, len(rows))
    base = {"survey_id": s.id, "status": s.status, "min_k": s.min_k}
    if release < s.min_k:
        why = ("Group poll results appear when the poll closes" if s.audience == "group" and s.status != "closed"
               else f"Results appear once at least {s.min_k} people have answered")
        return {**base, "released": False, "message": why}
    used = rows[:release]
    return {**base, "released": True, "responses": release,
            "updates_in_batches_of": BATCH if s.audience == "agora" and s.status != "closed" else None,
            "questions": [_summarise(q, [r.answers[q["id"]] for r in used if q["id"] in r.answers])
                          for q in s.questions]}


def _safe_cell(v: Any) -> Any:
    """Stop spreadsheet formula injection from free-text answers."""
    return "'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r") else v


def export(db: Session, survey_id: str, owner_id: str, fmt: str = "json") -> tuple[str, str]:
    """(media_type, body). Closed surveys only. Always includes the survey record for ethics files."""
    s = svc.owned(db, survey_id, owner_id)
    if s.status != "closed":
        raise Conflict("close the survey before exporting")
    summary = results(db, survey_id, owner_id)
    if not summary["released"]:
        raise Conflict(f"fewer than {s.min_k} answers: nothing can be exported without risking re-identification")
    rows: list[dict] = []
    if s.raw_export:
        attention = {q["id"] for q in s.questions if q["type"] == "attention"}
        rows = [{k: v for k, v in r.answers.items() if k not in attention} for r in _rows(db, s)]
        random.SystemRandom().shuffle(rows)
    record = {"title": s.title, "description": s.description, "consent_text": s.consent_text, "ethics": s.ethics,
              "questions": s.questions, "targeting": s.targeting, "min_k": s.min_k, "retention_days": s.retention_days,
              "opened": s.opens_at.date().isoformat() if s.opens_at else None,
              "closed": s.closes_at.date().isoformat() if s.closes_at else None}
    if fmt == "csv":
        if not s.raw_export:
            raise Conflict("respondents were not told about row-level export; use the JSON summary")
        buf = io.StringIO()
        w = csv.writer(buf)
        ids = [q["id"] for q in s.questions if q["type"] != "attention"]
        w.writerow(ids)
        for r in rows:
            w.writerow([_safe_cell("; ".join(map(str, r[i])) if isinstance(r.get(i), list) else r.get(i, ""))
                        for i in ids])
        return "text/csv", buf.getvalue()
    body = {"survey": record, "summary": summary, "rows": rows if s.raw_export else None}
    return "application/json", json.dumps(body, default=str)
