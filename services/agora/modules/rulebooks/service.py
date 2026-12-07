"""Group rulebooks: a private agreement between members on default ownership shares. Not law."""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.groups import member_ids
from agora.core.ids import utcnow
from agora.core.models import User

from .models import MemberExit, Rulebook

STATEMENT = ("A rulebook is an agreement between the members of this group about default shares. It is not law, not "
             "legal advice, and it cannot override the rights of a university, employer or funder (for example an "
             "employment contract or a grant agreement). Defaults are suggestions every member can object to.")
GOV_ACTION = "rulebook_adopt"
TOTAL = 10000
EXIT_RULES = ("keep_existing", "existing_only")
TEMPLATES: dict[str, dict[str, Any]] = {
    "equal": {"name": "Equal shares", "summary": "Every current human member gets an equal share.", "params": []},
    "by_contribution": {"name": "By contribution", "summary": "Shares follow counted contribution-ledger entries "
                        "(optionally weighted by kind). An AI agent's share goes to its owner.",
                        "params": ["kind_weights"]},
    "lab_owned": {"name": "Lab-owned with named inventors", "summary": "The lab or institution holds the claim; "
                  "people who did the work are listed as named inventors/contributors and must confirm.",
                  "params": ["lab_name"]},
    "funder_first": {"name": "Funder or employer first", "summary": "A funder/employer takes a fixed share, the "
                     "rest is split by contribution; the notice explains the funder's terms.",
                     "params": ["funder_name", "funder_bps", "notice"]},
}


def validate(template: str, params: dict | None) -> dict:
    if template not in TEMPLATES:
        raise ValueError(f"template must be one of {', '.join(TEMPLATES)}")
    p = dict(params or {})
    out: dict[str, Any] = {"objection_days": int(p.get("objection_days", 14)), "exit_rule": p.get("exit_rule", "keep_existing"),
                           "notice": str(p.get("notice") or "")[:2000]}
    if not 1 <= out["objection_days"] <= 90:
        raise ValueError("objection_days must be 1 to 90")
    if out["exit_rule"] not in EXIT_RULES:
        raise ValueError(f"exit_rule must be one of {', '.join(EXIT_RULES)}")
    if template == "by_contribution" or template == "funder_first":
        w = p.get("kind_weights") or {}
        if not all(isinstance(v, int) and v >= 0 for v in w.values()):
            raise ValueError("kind_weights must be non-negative integers")
        out["kind_weights"] = {str(k): v for k, v in w.items()}
    if template == "lab_owned":
        out["lab_name"] = str(p.get("lab_name") or "").strip()[:200]
        if not out["lab_name"]:
            raise ValueError("lab_owned needs lab_name")
    if template == "funder_first":
        out["funder_name"] = str(p.get("funder_name") or "").strip()[:200]
        bps = p.get("funder_bps")
        if not out["funder_name"] or not isinstance(bps, int) or not 0 < bps <= TOTAL:
            raise ValueError("funder_first needs funder_name and funder_bps in 1..10000")
        out["funder_bps"] = bps
    return out


def split_bps(weights: dict[str, int], total: int = TOTAL) -> dict[str, int]:
    """Largest-remainder split of `total` basis points; ties broken by key. Exact and deterministic."""
    weights = {k: v for k, v in weights.items() if v > 0}
    if not weights or total <= 0:
        return {}
    s = sum(weights.values())
    base = {k: (v * total) // s for k, v in weights.items()}
    rem = total - sum(base.values())
    order = sorted(weights, key=lambda k: (-((weights[k] * total) % s), k))
    for k in order[:rem]:
        base[k] += 1
    return base


def active(db: Session, group_id: str) -> Rulebook | None:
    return db.execute(select(Rulebook).where(Rulebook.group_id == group_id, Rulebook.status == "active")).scalars().first()


def _excluded(db: Session, group_id: str) -> set[str]:
    return set(db.execute(select(MemberExit.user_id).where(MemberExit.group_id == group_id,
                                                          MemberExit.rule == "existing_only")).scalars())


def _owner_of(db: Session, user_id: str) -> str:
    u = db.get(User, user_id)
    return u.owner_user_id if u is not None and u.is_agent and u.owner_user_id else user_id


def contribution_weights(db: Session, group_id: str, subject_id: str | None, kind_weights: dict | None) -> dict[str, int]:
    if not subject_id:
        return {}
    try:
        from agora.modules.ledger import api as ledger_api

        entries = ledger_api.contributions_for(db, "project", subject_id)
    except Exception:  # noqa: BLE001 - ledger missing: fall back to equal shares
        return {}
    excluded, kw, w = _excluded(db, group_id), kind_weights or {}, {}  # type: ignore[var-annotated]
    for e in entries:
        if e.get("group_id") not in (None, group_id) or e.get("status") in ("superseded", "disputed"):
            continue
        uid = _owner_of(db, str(e.get("user_id")))  # agents cannot own: the share goes to the owner
        if uid in excluded:
            continue
        w[uid] = w.get(uid, 0) + int(kw.get(e.get("kind"), 1))
    return w


def default_owners(db: Session, group_id: str, subject_id: str | None = None) -> dict | None:
    rb = active(db, group_id)
    if rb is None:
        return None
    p, notes = rb.params or {}, []
    humans = [u for u in sorted(member_ids(db, group_id, humans_only=True)) if u not in _excluded(db, group_id)]
    equal = {u: 1 for u in humans}
    owners: list[dict] = []
    contributors: list[str] = []
    if rb.template == "equal":
        owners = [{"user_id": u, "share_bps": b, "basis": "rulebook: equal shares"} for u, b in sorted(split_bps(equal).items())]
    elif rb.template in ("by_contribution", "funder_first"):
        w = contribution_weights(db, group_id, subject_id, p.get("kind_weights"))
        if not w:
            notes.append("no counted ledger entries: fell back to equal shares among current members")
            w = equal
        rest = TOTAL - (p.get("funder_bps", 0) if rb.template == "funder_first" else 0)
        if rb.template == "funder_first":
            owners.append({"user_id": None, "name": p["funder_name"], "share_bps": p["funder_bps"],
                           "basis": "rulebook: funder/employer first"})
        owners += [{"user_id": u, "share_bps": b, "basis": "rulebook: by contribution"}
                   for u, b in sorted(split_bps(w, rest).items())]
        owners = [o for o in owners if o["share_bps"] > 0]
    elif rb.template == "lab_owned":
        owners = [{"user_id": None, "name": p["lab_name"], "share_bps": TOTAL, "basis": "rulebook: lab-owned"}]
        contributors = sorted(contribution_weights(db, group_id, subject_id, None)) or humans
    return {"owners": owners, "contributor_ids": contributors, "rulebook_id": rb.id, "template": rb.template,
            "version": rb.version, "notice": p.get("notice", ""), "notes": notes,
            "objection_until": (utcnow() + timedelta(days=p.get("objection_days", 14))).isoformat(),
            "statement": STATEMENT}


def propose(db: Session, group_id: str, user_id: str, template: str, params: dict | None) -> Rulebook:
    clean = validate(template, params)
    prev = db.execute(select(Rulebook).where(Rulebook.group_id == group_id).order_by(Rulebook.version.desc())).scalars().first()
    rb = Rulebook(group_id=group_id, template=template, params=clean, version=(prev.version + 1) if prev else 1,
                  status="proposed", proposed_by=user_id)
    db.add(rb)
    db.flush()
    from agora.modules.governance import api as gov_api

    verb = "Amend" if active(db, group_id) else "Adopt"
    prop = gov_api.propose(db, group_id, user_id, GOV_ACTION, {"rulebook_id": rb.id},
                           f"{verb} IP rulebook: {TEMPLATES[template]['name']}")
    rb.proposal_id = prop["id"]
    db.flush()
    return rb


def on_vote_passed(db: Session, proposal: dict) -> dict:
    rb = db.get(Rulebook, (proposal.get("payload") or {}).get("rulebook_id"))
    if rb is None or rb.group_id != proposal.get("group_id") or rb.status != "proposed":
        return {"error": "rulebook not found or not pending"}
    old = active(db, rb.group_id)
    if old is not None:
        old.status = "superseded"
    rb.status = "active"
    db.flush()
    events.publish(db, "rulebooks.adopted", {"group_id": rb.group_id, "rulebook_id": rb.id, "template": rb.template,
                                             "version": rb.version})
    return {"rulebook_id": rb.id, "status": "active"}


def record_exit(db: Session, group_id: str, user_id: str) -> MemberExit | None:
    rb = active(db, group_id)
    if rb is None:
        return None
    ex = MemberExit(group_id=group_id, user_id=user_id, rule=(rb.params or {}).get("exit_rule", "keep_existing"), at=utcnow())
    db.add(ex)
    db.flush()
    return ex


def to_dict(rb: Rulebook) -> dict:
    return {"id": rb.id, "group_id": rb.group_id, "template": rb.template, "template_name": TEMPLATES[rb.template]["name"],
            "summary": TEMPLATES[rb.template]["summary"], "params": rb.params, "version": rb.version,
            "status": rb.status, "proposal_id": rb.proposal_id, "proposed_by": rb.proposed_by,
            "created_at": rb.created_at.isoformat(), "statement": STATEMENT}
