"""Append-only contribution ledger: log, confirm / dispute, correct, summarise."""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events, groups
from agora.core.errors import BadRequest, Conflict, NotFound

from .models import LedgerContribution, LedgerReview

KINDS = ["idea", "data", "code", "writing", "analysis", "review", "funding", "supervision", "other"]


def _clean_list(items: list[str] | None, limit: int = 20) -> list[str]:
    return [str(i)[:500] for i in (items or [])][:limit]


def log_contribution(db: Session, group_id: str, subject_id: str, user_id: str, kind: str, description: str,
                     links: list[str] | None = None, hashes: list[str] | None = None, on: date | None = None,
                     corrects_id: str | None = None, credit_roles: list[str] | None = None) -> LedgerContribution:
    groups.require_member(db, group_id, user_id)
    if kind not in KINDS:
        raise BadRequest(f"kind must be one of {', '.join(KINDS)}")
    if not subject_id.strip():
        raise BadRequest("subject_id required")
    if corrects_id:
        old = db.get(LedgerContribution, corrects_id)
        if old is None or old.group_id != group_id:
            raise NotFound("entry to correct not found")
        if old.user_id != user_id:
            raise BadRequest("only the author of an entry can correct it")
    if credit_roles:
        from .credit import CREDIT_ROLES

        bad = [r for r in credit_roles if r not in CREDIT_ROLES]
        if bad:
            raise BadRequest(f"unknown CRediT role: {bad[0]}")
    c = LedgerContribution(group_id=group_id, subject_id=subject_id.strip()[:128], user_id=user_id, kind=kind,
                           description=description[:4000], links=_clean_list(links), hashes=_clean_list(hashes),
                           credit_roles=list(credit_roles or []), on=on or date.today(), corrects_id=corrects_id)
    db.add(c)
    db.flush()
    events.publish(db, "ledger.contribution_logged", {"contribution_id": c.id, "group_id": group_id,
                                                     "subject_id": c.subject_id, "user_id": user_id, "kind": kind})
    return c


def review(db: Session, contribution_id: str, user_id: str, verdict: str, note: str = "") -> LedgerReview:
    c = db.get(LedgerContribution, contribution_id)
    if c is None:
        raise NotFound("entry not found")
    groups.require_member(db, c.group_id, user_id)
    if verdict not in ("confirm", "dispute"):
        raise BadRequest("verdict must be confirm or dispute")
    if c.user_id == user_id:
        raise BadRequest("you cannot review your own entry")
    existing = db.execute(select(LedgerReview).where(LedgerReview.contribution_id == c.id, LedgerReview.user_id == user_id)).scalar_one_or_none()
    if existing:
        raise Conflict("you already reviewed this entry")
    r = LedgerReview(contribution_id=c.id, user_id=user_id, verdict=verdict, note=note[:1000])
    db.add(r)
    db.flush()
    if verdict == "dispute":
        events.publish(db, "ledger.contribution_disputed", {"contribution_id": c.id, "group_id": c.group_id, "by": user_id})
    return r


def _reviews(db: Session, ids: list[str]) -> dict[str, list[LedgerReview]]:
    out: dict[str, list[LedgerReview]] = defaultdict(list)
    if ids:
        for r in db.execute(select(LedgerReview).where(LedgerReview.contribution_id.in_(ids))).scalars():
            out[r.contribution_id].append(r)
    return out


def entries(db: Session, group_id: str, subject_id: str | None = None, user_id: str | None = None) -> list[dict[str, Any]]:
    stmt = select(LedgerContribution).where(LedgerContribution.group_id == group_id)
    if subject_id:
        stmt = stmt.where(LedgerContribution.subject_id == subject_id)
    if user_id:
        stmt = stmt.where(LedgerContribution.user_id == user_id)
    rows = list(db.execute(stmt.order_by(LedgerContribution.on, LedgerContribution.created_at)).scalars())
    # superseded = referenced by a correction (look across the group, not just the filtered rows)
    corrected = set(db.execute(select(LedgerContribution.corrects_id).where(
        LedgerContribution.group_id == group_id, LedgerContribution.corrects_id.is_not(None))).scalars())
    revs = _reviews(db, [r.id for r in rows])
    out = []
    for r in rows:
        confirms = sum(1 for x in revs[r.id] if x.verdict == "confirm")
        disputes = sum(1 for x in revs[r.id] if x.verdict == "dispute")
        status = "disputed" if disputes and disputes >= confirms else ("confirmed" if confirms else "unconfirmed")
        if r.id in corrected:
            status = "superseded"
        out.append({"id": r.id, "group_id": r.group_id, "subject_id": r.subject_id, "user_id": r.user_id, "kind": r.kind,
                    "description": r.description, "links": r.links, "hashes": r.hashes, "credit_roles": r.credit_roles,
                    "date": r.on.isoformat(), "corrects_id": r.corrects_id, "status": status,
                    "confirmations": confirms, "disputes": disputes})
    return out


def summary(db: Session, group_id: str, subject_id: str | None = None) -> dict[str, Any]:
    live = [e for e in entries(db, group_id, subject_id) if e["status"] != "superseded"]
    by_subject: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    by_person: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for e in live:
        by_subject[e["subject_id"]][e["kind"]] += 1
        by_person[e["user_id"]][e["kind"]] += 1
    return {"entries": len(live), "disputed": sum(1 for e in live if e["status"] == "disputed"),
            "per_subject": {k: dict(v) for k, v in by_subject.items()},
            "per_person": {k: dict(v) for k, v in by_person.items()}}
