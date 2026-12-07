from __future__ import annotations

import contextlib
import re
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agora.core import events, groups
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.models import Group
from agora.core.notify import notify

from . import calc, location
from .models import (
    CMContribution,
    CMCoop,
    CMLicense,
    CMMember,
    CMModelVersion,
    CMRound,
    CMStatement,
)

STATEMENT = ("This is an agreement between the member groups, not a legal entity. It needs legal review before anyone relies on "
             "it, including the university data rules of each member. It is not legal advice. Agora moves no money.")
ACTIONS = ("admit_member", "start_round", "release_model", "license_outsider", "distribute_revenue")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
DEFAULT_RULEBOOK: dict[str, Any] = {
    "voting_weights": "equal",  # equal | contribution
    "admission": "council vote (action admit_member)",
    "exit": {"notice_days": 30, "data_policy": "exclude_from_future", "retain_released_shares": True},
    "ownership_basis": "contribution",  # equal | contribution (how model version shares are split)
    "licence": "custom", "licence_text": "Members may use the model for research; outside use needs a council vote.",
    "revenue_split_bps": {"reserve": 1000},  # kept by the co-op; the rest follows ownership shares
}


def validate_rulebook(rb: dict[str, Any] | None) -> dict[str, Any]:
    out = {**DEFAULT_RULEBOOK, **(rb or {})}
    out["exit"] = {**DEFAULT_RULEBOOK["exit"], **(out.get("exit") or {})}
    if out["voting_weights"] not in ("equal", "contribution") or out["ownership_basis"] not in ("equal", "contribution"):
        raise BadRequest("voting_weights and ownership_basis must be equal or contribution")
    if out["exit"]["data_policy"] not in ("exclude_from_future", "purge_request"):
        raise BadRequest("exit.data_policy must be exclude_from_future or purge_request")
    reserve = int((out.get("revenue_split_bps") or {}).get("reserve", 0))
    if not 0 <= reserve <= calc.TOTAL_BPS:
        raise BadRequest("revenue_split_bps.reserve must be 0..10000")
    out["revenue_split_bps"] = {"reserve": reserve}
    return out


def get_coop(db: Session, coop_id: str) -> CMCoop:
    c = db.get(CMCoop, coop_id)
    if c is None:
        raise NotFound("co-op not found")
    return c


def members(db: Session, coop_id: str, status: str | None = "active") -> list[CMMember]:
    stmt = select(CMMember).where(CMMember.coop_id == coop_id)
    if status:
        stmt = stmt.where(CMMember.status == status)
    return list(db.execute(stmt.order_by(CMMember.created_at)).scalars())


def require_council(db: Session, coop: CMCoop, user_id: str) -> None:
    if not groups.is_member(db, coop.council_group_id, user_id):
        raise NotFound("co-op not found")


def create_coop(db: Session, user_id: str, group_id: str, name: str, purpose: str, base_model: str,
                rulebook: dict[str, Any] | None, loc: dict[str, Any] | None) -> CMCoop:
    groups.require_group_admin(db, group_id, user_id)
    rb = validate_rulebook(rulebook)
    loc = loc or {"kind": "workspace", "ref": ""}
    if loc.get("kind") not in location.KINDS:
        raise BadRequest("training_location.kind must be workspace or neutral_ground")
    council = groups.create_group(db, f"{name} council", user_id, description="Co-op council: one representative per member group",
                                  kind="coop")
    coop = CMCoop(name=name, purpose=purpose, base_model=base_model, council_group_id=council.id, created_by=user_id,
                  rulebook=rb, training_location=loc)
    db.add(coop)
    db.flush()
    db.add(CMMember(coop_id=coop.id, group_id=group_id, rep_user_id=user_id, status="active"))
    db.flush()
    return coop


def apply(db: Session, user_id: str, coop_id: str, group_id: str) -> CMMember:
    coop = get_coop(db, coop_id)
    groups.require_group_admin(db, group_id, user_id)
    if db.execute(select(CMMember).where(CMMember.coop_id == coop_id, CMMember.group_id == group_id)).scalar_one_or_none():
        raise Conflict("already applied or a member")
    m = CMMember(coop_id=coop_id, group_id=group_id, rep_user_id=user_id, status="pending")
    db.add(m)
    db.flush()
    for uid in groups.member_ids(db, coop.council_group_id, humans_only=True):
        notify(db, uid, "coopmodel.application", "A group applied to join your co-op", coop.name, {"coop_id": coop_id, "member_id": m.id})
    return m


def propose(db: Session, user_id: str, coop_id: str, action: str, payload: dict[str, Any], title: str) -> dict[str, Any]:
    coop = get_coop(db, coop_id)
    require_council(db, coop, user_id)
    if action not in ACTIONS:
        raise BadRequest(f"action must be one of {', '.join(ACTIONS)}")
    from agora.modules.governance import api as gov

    return gov.propose(db, coop.council_group_id, user_id, f"coopmodel_{action}", {**payload, "coop_id": coop_id}, title)


# ---- contributions
def add_contribution(db: Session, user_id: str, coop_id: str, group_id: str, name: str, descriptor: dict[str, Any],
                     sha256: str, weight: int) -> CMContribution:
    get_coop(db, coop_id)
    m = db.execute(select(CMMember).where(CMMember.coop_id == coop_id, CMMember.group_id == group_id,
                                          CMMember.status == "active")).scalar_one_or_none()
    if m is None:
        raise Forbidden("your group is not an active member")
    groups.require_member(db, group_id, user_id)
    if not HEX64.match(sha256.lower()):
        raise BadRequest("sha256 must be 64 hex characters")
    if weight < 1:
        raise BadRequest("weight must be at least 1")
    c = CMContribution(coop_id=coop_id, group_id=group_id, submitted_by=user_id, name=name, descriptor=descriptor,
                       sha256=sha256.lower(), weight=weight)
    db.add(c)
    db.flush()
    with contextlib.suppress(Exception):
        from agora.modules.seal import api as seal

        c.seal_id = seal.seal_hash(db, user_id, c.sha256, "coop_dataset", {"coop_id": coop_id, "name": name})["seal_id"]
    db.flush()
    return c


def withdraw_contribution(db: Session, user_id: str, contribution_id: str) -> CMContribution:
    c = db.get(CMContribution, contribution_id)
    if c is None:
        raise NotFound()
    groups.require_group_admin(db, c.group_id, user_id) if c.submitted_by != user_id else groups.require_member(db, c.group_id, user_id)
    c.status = "withdrawn"
    db.flush()
    return c


def active_units(db: Session, coop_id: str) -> dict[str, int]:
    units: dict[str, int] = {}
    live = {m.group_id for m in members(db, coop_id)}
    for c in db.execute(select(CMContribution).where(CMContribution.coop_id == coop_id, CMContribution.status == "active")).scalars():
        if c.group_id in live:
            units[c.group_id] = units.get(c.group_id, 0) + c.weight
    return units


# ---- governance handlers (called by governance when a vote passes)
def _coop_for(db: Session, p: dict[str, Any]) -> CMCoop:
    coop = get_coop(db, str(p["payload"].get("coop_id")))
    if p["group_id"] != coop.council_group_id:  # a vote in some other group can never act on this co-op
        raise Forbidden("proposal did not come from this co-op's council")
    _weighted_check(db, coop, p)
    return coop


def _weighted_check(db: Session, coop: CMCoop, p: dict[str, Any]) -> None:
    if coop.rulebook.get("voting_weights") != "contribution":
        return
    from agora.modules.governance.models import GovVote

    units = active_units(db, coop.id)
    rep_group = {m.rep_user_id: m.group_id for m in members(db, coop.id)}
    yes = no = 0
    for v in db.execute(select(GovVote).where(GovVote.proposal_id == p["id"])).scalars():
        w = units.get(rep_group.get(v.user_id, ""), 0) or 1
        yes += w if v.choice == "yes" else 0
        no += w if v.choice == "no" else 0
    thr = (p.get("rules") or {}).get("threshold", "simple")
    ok = yes * 3 >= (yes + no) * 2 if thr == "two_thirds" else (no == 0 and yes > 0 if thr == "unanimous" else yes > no)
    if not ok:
        raise Forbidden("the contribution-weighted tally did not pass")


def h_admit_member(db: Session, p: dict[str, Any]) -> dict[str, Any]:
    coop = _coop_for(db, p)
    m = db.get(CMMember, str(p["payload"].get("member_id")))
    if m is None or m.coop_id != coop.id or m.status != "pending":
        raise BadRequest("no such pending application")
    m.status = "active"
    groups.add_member(db, coop.council_group_id, m.rep_user_id)
    events.publish(db, "coopmodel.member_admitted", {"coop_id": coop.id, "group_id": m.group_id})
    return {"admitted_group": m.group_id}


def h_start_round(db: Session, p: dict[str, Any]) -> dict[str, Any]:
    coop = _coop_for(db, p)
    units = active_units(db, coop.id)
    if not units:
        raise BadRequest("no active contributions")
    contribs = [c for c in db.execute(select(CMContribution).where(
        CMContribution.coop_id == coop.id, CMContribution.status == "active")).scalars() if c.group_id in units]
    n = (db.execute(select(func.max(CMRound.number)).where(CMRound.coop_id == coop.id)).scalar() or 0) + 1
    loc = {**coop.training_location, **{k: v for k, v in (p["payload"].get("location") or {}).items() if k in ("kind", "ref")}}
    if loc.get("kind") not in location.KINDS:
        raise BadRequest("bad training location")
    ref = location.get_location(loc["kind"]).start(coop.id, n, [c.sha256 for c in contribs], coop.base_model)
    r = CMRound(coop_id=coop.id, number=n, proposal_id=p["id"], location=loc, contribution_ids=[c.id for c in contribs],
                weights=units, job_ref=ref)
    db.add(r)
    db.flush()
    return {"round_id": r.id, "job_ref": ref}


def complete_round(db: Session, user_id: str, round_id: str, model_sha256: str) -> CMModelVersion:
    r = db.get(CMRound, round_id)
    if r is None:
        raise NotFound()
    coop = get_coop(db, r.coop_id)
    require_council(db, coop, user_id)
    if r.status != "running":
        raise Conflict("round already completed")
    if not HEX64.match(model_sha256.lower()):
        raise BadRequest("sha256 must be 64 hex characters")
    shares = calc.ownership_shares(coop.rulebook["ownership_basis"], r.weights)
    v = CMModelVersion(coop_id=coop.id, version=r.number, round_id=r.id, sha256=model_sha256.lower(), shares=shares,
                       register_history=[{"event": "created", "shares": shares}])
    r.status = "done"
    db.add(v)
    db.flush()
    return v


def h_release_model(db: Session, p: dict[str, Any]) -> dict[str, Any]:
    coop = _coop_for(db, p)
    v = db.get(CMModelVersion, str(p["payload"].get("version_id")))
    if v is None or v.coop_id != coop.id or v.status != "trained":
        raise BadRequest("no such unreleased model version")
    v.status, v.licence = "released", coop.rulebook["licence"]
    ms = {m.group_id: m for m in members(db, coop.id, None)}
    contributors = [{"user_id": ms[g].rep_user_id if g in ms else None, "name": (db.get(Group, g).name if db.get(Group, g) else g),
                     "roles": [f"co-owner {bps} bps"]} for g, bps in sorted(v.shares.items())]
    with contextlib.suppress(Exception):
        from agora.modules.ipregistry import api as ipr

        lic = coop.rulebook["licence"]
        meta: dict[str, Any] = {"description": f"Co-op model {coop.name} v{v.version}. {STATEMENT}",
                                "ownership_shares_bps": v.shares}
        if lic == "custom" or lic not in ("CC-BY-4.0", "CC0-1.0", "MIT", "Apache-2.0"):
            lic, meta["license_text"] = "custom", coop.rulebook.get("licence_text") or "See co-op rulebook"
        rec = ipr.register(db, coop.created_by, "result", f"{coop.name} v{v.version}", v.sha256, lic, contributors, meta)
        v.ip_record_id = rec["id"]
    events.publish(db, "coopmodel.released", {"coop_id": coop.id, "version_id": v.id})
    return {"version_id": v.id, "ip_record_id": v.ip_record_id}


def h_license_outsider(db: Session, p: dict[str, Any]) -> dict[str, Any]:
    coop = _coop_for(db, p)
    v = db.get(CMModelVersion, str(p["payload"].get("version_id")))
    if v is None or v.coop_id != coop.id or v.status != "released":
        raise BadRequest("only released versions can be licensed")
    lic = CMLicense(coop_id=coop.id, version_id=v.id, licensee=str(p["payload"].get("licensee", ""))[:300],
                    terms=str(p["payload"].get("terms", ""))[:4000], proposal_id=p["id"])
    db.add(lic)
    db.flush()
    return {"license_id": lic.id}


def make_statement(db: Session, coop: CMCoop, version_id: str, amount_minor: int, currency: str, period: str,
                   proposal_id: str | None = None) -> CMStatement:
    v = db.get(CMModelVersion, version_id)
    if v is None or v.coop_id != coop.id or v.status != "released":
        raise BadRequest("revenue is distributed for released versions only")
    try:
        reserve, lines = calc.revenue_lines(int(amount_minor), coop.rulebook["revenue_split_bps"]["reserve"], v.shares)
    except ValueError as exc:
        raise BadRequest(str(exc)) from exc
    s = CMStatement(coop_id=coop.id, version_id=v.id, period=period, amount_minor=int(amount_minor), currency=currency,
                    reserve_minor=reserve, lines=lines, proposal_id=proposal_id)
    db.add(s)
    db.flush()
    return s


def h_distribute_revenue(db: Session, p: dict[str, Any]) -> dict[str, Any]:
    coop = _coop_for(db, p)
    pl = p["payload"]
    s = make_statement(db, coop, str(pl.get("version_id")), int(pl.get("amount_minor", 0)), str(pl.get("currency", "USD")),
                       str(pl.get("period", "")), p["id"])
    return {"statement_id": s.id, "note": "statement only; pay out via payments/escrow sandbox"}


# ---- exit
def leave(db: Session, user_id: str, coop_id: str, group_id: str) -> dict[str, Any]:
    coop = get_coop(db, coop_id)
    m = db.execute(select(CMMember).where(CMMember.coop_id == coop_id, CMMember.group_id == group_id,
                                          CMMember.status == "active")).scalar_one_or_none()
    if m is None:
        raise NotFound("not an active member")
    groups.require_group_admin(db, group_id, user_id)
    if len(members(db, coop_id)) <= 1:
        raise Conflict("the last member cannot leave; dissolve the co-op instead")
    from agora.core.ids import utcnow

    m.status, m.left_at = "left", utcnow()
    with contextlib.suppress(Exception):
        groups.remove_member(db, coop.council_group_id, m.rep_user_id)
    ex = coop.rulebook["exit"]
    for c in db.execute(select(CMContribution).where(CMContribution.coop_id == coop_id, CMContribution.group_id == group_id,
                                                     CMContribution.status == "active")).scalars():
        c.status = "withdrawn"
    touched = []
    for v in db.execute(select(CMModelVersion).where(CMModelVersion.coop_id == coop_id)).scalars():
        if group_id not in v.shares or len(v.shares) < 2:
            continue
        if v.status == "released" and ex.get("retain_released_shares", True):
            continue
        v.shares = calc.redistribute(v.shares, group_id)
        v.register_history = [*v.register_history, {"event": "member_exit", "group_id": group_id, "shares": v.shares}]
        touched.append(v.id)
    events.publish(db, "coopmodel.member_left", {"coop_id": coop_id, "group_id": group_id})
    return {"left": group_id, "data_policy": ex["data_policy"], "future_versions_exclude_their_data": True,
            "purge_requested": ex["data_policy"] == "purge_request", "reregistered_versions": touched,
            "notice_days": ex.get("notice_days")}


def coop_view(db: Session, coop: CMCoop) -> dict[str, Any]:
    return {"id": coop.id, "name": coop.name, "purpose": coop.purpose, "base_model": coop.base_model, "rulebook": coop.rulebook,
            "training_location": coop.training_location, "council_group_id": coop.council_group_id, "status": coop.status,
            "members": [{"group_id": m.group_id, "status": m.status} for m in members(db, coop.id, None)],
            "statement": STATEMENT}
