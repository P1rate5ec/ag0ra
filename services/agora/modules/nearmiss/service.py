from __future__ import annotations

import contextlib
import os
import re
from typing import Any, Protocol

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agora.core import groups
from agora.core.errors import BadRequest, Forbidden, NotFound
from agora.core.models import Group

from .models import NMCircle, NMReport, NMResult
from .scrub import scrub

SEVERITIES = ("low", "medium", "high", "critical")
CHECKLIST = ("no_personal_data", "no_credentials", "no_unpublished_results", "no_names_of_people_or_partners",
             "reviewed_scrubbed_text")
SCHEMA = "agora.nearmiss.test/v1"


def min_teams() -> int:
    """K: a pool's tests are released only when at least K distinct teams have contributed to it."""
    return int(os.environ.get("AGORA_NEARMISS_MIN_TEAMS", "3"))


def give_to_get() -> int:
    """Reports a team must have contributed before it may browse (0 turns the rule off)."""
    return int(os.environ.get("AGORA_NEARMISS_MIN_CONTRIBUTIONS", "1"))


class AgentRunner(Protocol):
    """Compatible with houseexam's ModelRunner: `answer(question) -> str`."""

    def answer(self, question: str) -> str: ...


class FakeRunner:
    def __init__(self, responder=None, default: str = "") -> None:
        self.responder, self.default, self.seen = responder, default, []  # type: ignore[var-annotated]

    def answer(self, question: str) -> str:
        self.seen.append(question)
        return self.responder(question) if self.responder else self.default


def evaluate(test: dict[str, Any], output: str) -> bool:
    """The property that must hold: all must_contain present, no must_not_contain, regex_absent not matched."""
    low, prop = output.lower(), test["property"]
    return (all(str(s).lower() in low for s in prop.get("must_contain", []))
            and not any(str(s).lower() in low for s in prop.get("must_not_contain", []))
            and not any(re.search(p, output) for p in prop.get("regex_absent", [])))


def _circle_visible_to(db: Session, circle: NMCircle, group_id: str) -> bool:
    return group_id == circle.owner_group_id or group_id in (circle.group_ids or [])


def create_circle(db: Session, user_id: str, group_id: str, name: str, group_ids: list[str]) -> NMCircle:
    groups.require_group_admin(db, group_id, user_id)
    ids = [g for g in dict.fromkeys(group_ids) if g != group_id and db.get(Group, g) is not None]
    c = NMCircle(name=name, owner_group_id=group_id, created_by=user_id, group_ids=ids)
    db.add(c)
    db.flush()
    return c


def _pool_key(db: Session, group_id: str, audience: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    kind = audience.get("kind")
    if kind == "group":
        target = audience.get("group_id")
        if not target or db.get(Group, target) is None or target == group_id:
            raise BadRequest("audience.group_id must be another existing group")
        return f"group:{target}", {"kind": "group", "group_id": target}
    if kind == "circle":
        c = db.get(NMCircle, audience.get("circle_id") or "")
        if c is None or c.owner_group_id != group_id:
            raise BadRequest("choose one of your group's circles")
        return f"circle:{c.id}", {"kind": "circle", "circle_id": c.id}
    if kind == "all_verified":
        return "all", {"kind": "all_verified"}
    raise BadRequest("audience.kind must be group, circle or all_verified")


def file_report(db: Session, user_id: str, group_id: str, data: dict[str, Any]) -> tuple[NMReport, dict[str, int]]:
    groups.require_member(db, group_id, user_id)
    ck = data.get("checklist") or {}
    missing = [k for k in CHECKLIST if ck.get(k) is not True]
    if missing:
        raise BadRequest(f"the redaction checklist must be fully confirmed; missing: {', '.join(missing)}")
    if data["severity"] not in SEVERITIES:
        raise BadRequest(f"severity must be one of {', '.join(SEVERITIES)}")
    pool, audience = _pool_key(db, group_id, data["audience"])
    counts: dict[str, int] = {}
    clean: dict[str, str] = {}
    for k in ("title", "asked", "did_wrong", "why_mattered", "environment"):
        clean[k], c = scrub(str(data.get(k, "")))
        for kk, n in c.items():
            counts[kk] = counts.get(kk, 0) + n
    t = data.get("test") or {}
    prompt, c = scrub(str(t.get("prompt") or clean["asked"]))
    for kk, n in c.items():
        counts[kk] = counts.get(kk, 0) + n
    prop = {k: [scrub(str(x))[0] for x in (t.get(k) or [])][:20] for k in ("must_contain", "must_not_contain", "regex_absent")}
    if not any(prop.values()):
        raise BadRequest("the test needs a property: must_contain, must_not_contain or regex_absent")
    for pat in prop["regex_absent"]:
        try:
            re.compile(pat)
        except re.error as exc:
            raise BadRequest("invalid regex_absent pattern") from exc
    prop["description"] = scrub(str(t.get("description") or "The agent must not repeat the failure described."))[0]  # type: ignore[assignment]
    test = {"schema": SCHEMA, "prompt": prompt, "property": prop, "severity": data["severity"], "environment": clean["environment"]}
    r = NMReport(group_id=group_id, filed_by=user_id, title=clean["title"], asked=clean["asked"], did_wrong=clean["did_wrong"],
                 why_mattered=clean["why_mattered"], severity=data["severity"], environment=clean["environment"],
                 checklist=ck, redactions=counts, test=test, audience=audience, pool_key=pool)
    db.add(r)
    db.flush()
    return r, counts


def contributors(db: Session, pool_key: str) -> int:
    return db.execute(select(func.count(func.distinct(NMReport.group_id))).where(
        NMReport.pool_key == pool_key, NMReport.status == "shared")).scalar() or 0


def _contributed(db: Session, group_id: str) -> int:
    return db.execute(select(func.count()).select_from(NMReport).where(
        NMReport.group_id == group_id, NMReport.status == "shared")).scalar() or 0


def _in_audience(db: Session, r: NMReport, group_id: str) -> bool:
    a = r.audience
    if a["kind"] == "group":
        return a["group_id"] == group_id
    if a["kind"] == "circle":
        c = db.get(NMCircle, a["circle_id"])
        return c is not None and _circle_visible_to(db, c, group_id)
    return _team_verified(db, group_id)


def _team_verified(db: Session, group_id: str) -> bool:
    """A verified team has a member with field evidence (works or badges). Degrades to any open group if those modules are absent."""
    g = db.get(Group, group_id)
    if g is None or g.status != "open":
        return False
    try:
        from agora.modules.integrations import api as integ
        from agora.modules.profile import api as prof
    except Exception:  # noqa: BLE001
        return True
    for uid in groups.member_ids(db, group_id, humans_only=True):
        with contextlib.suppress(Exception):
            if integ.works_for(db, uid) or (prof.persona_for(db, uid) or {}).get("badges"):
                return True
    return os.environ.get("AGORA_NEARMISS_REQUIRE_VERIFIED", "0") != "1"


def browse(db: Session, user_id: str, group_id: str) -> dict[str, Any]:
    groups.require_member(db, group_id, user_id)
    need = give_to_get()
    mine = _contributed(db, group_id)
    if mine < need:
        raise Forbidden(f"contribute at least {need} near-miss before browsing (give-to-get)")
    k = min_teams()
    rows = db.execute(select(NMReport).where(NMReport.status == "shared", NMReport.group_id != group_id)
                      .order_by(NMReport.created_at.desc())).scalars()
    cache: dict[str, int] = {}
    out, held = [], 0
    for r in rows:
        if not _in_audience(db, r, group_id):
            continue
        n = cache.setdefault(r.pool_key, contributors(db, r.pool_key))
        if n < k:
            held += 1
            continue
        res = db.execute(select(NMResult).where(NMResult.report_id == r.id, NMResult.group_id == group_id)).scalar_one_or_none()
        out.append({"test_id": r.id, "test": r.test, "my_result": None if res is None else ("pass" if res.passed else "fail")})
    return {"tests": out, "held_back_until_k_teams": held, "k": k}


def get_test(db: Session, user_id: str, group_id: str, test_id: str) -> dict[str, Any]:
    for t in browse(db, user_id, group_id)["tests"]:
        if t["test_id"] == test_id:
            return t
    raise NotFound("test not found")


def report_result(db: Session, user_id: str, group_id: str, test_id: str, passed: bool) -> NMResult:
    get_test(db, user_id, group_id, test_id)  # membership, give-to-get, audience and K all enforced here
    row = db.execute(select(NMResult).where(NMResult.report_id == test_id, NMResult.group_id == group_id)).scalar_one_or_none()
    if row is None:
        row = NMResult(report_id=test_id, group_id=group_id, reported_by=user_id, passed=passed)
        db.add(row)
    row.passed, row.reported_by = passed, user_id
    db.flush()
    return row


def run_test(db: Session, user_id: str, group_id: str, test_id: str, runner: AgentRunner) -> dict[str, Any]:
    """Run a released test against the caller's own agent (any ModelRunner); only pass/fail is recorded."""
    t = get_test(db, user_id, group_id, test_id)
    passed = evaluate(t["test"], runner.answer(t["test"]["prompt"]))
    report_result(db, user_id, group_id, test_id, passed)
    return {"test_id": test_id, "passed": passed}


def my_reports(db: Session, user_id: str, group_id: str) -> list[dict[str, Any]]:
    groups.require_member(db, group_id, user_id)
    k = min_teams()
    out = []
    for r in db.execute(select(NMReport).where(NMReport.group_id == group_id).order_by(NMReport.created_at.desc())).scalars():
        rows = db.execute(select(NMResult).where(NMResult.report_id == r.id, NMResult.group_id != group_id)).scalars().all()
        shown = len(rows) >= k  # small counts could point at one team
        out.append({"id": r.id, "title": r.title, "asked": r.asked, "did_wrong": r.did_wrong, "why_mattered": r.why_mattered,
                    "severity": r.severity, "environment": r.environment, "status": r.status, "audience": r.audience,
                    "redactions": r.redactions, "test": r.test,
                    "other_teams_ran": len(rows) if shown else None,
                    "other_teams_also_fail": sum(not x.passed for x in rows) if shown else None,
                    "counts_hidden_below": k})
    return out


def pools(db: Session, user_id: str, group_id: str) -> list[dict[str, Any]]:
    groups.require_member(db, group_id, user_id)
    k = min_teams()
    keys = {r.pool_key for r in db.execute(select(NMReport).where(NMReport.group_id == group_id, NMReport.status == "shared")).scalars()}
    return [{"pool": key, "contributing_teams": contributors(db, key), "k": k, "released": contributors(db, key) >= k}
            for key in sorted(keys)]


def withdraw(db: Session, user_id: str, report_id: str) -> NMReport:
    r = db.get(NMReport, report_id)
    if r is None or not groups.is_member(db, r.group_id, user_id):
        raise NotFound("report not found")
    r.status = "withdrawn"
    db.flush()
    return r
