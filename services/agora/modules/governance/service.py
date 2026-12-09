"""Charters and votes."""
from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agora.core import events, groups
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.ids import utcnow
from agora.core.notify import notify

from .models import GovCharter, GovProposal, GovVote

log = logging.getLogger("agora.governance")

THRESHOLDS = ("simple", "two_thirds", "unanimous")
CHARTER_TEMPLATES: dict[str, dict[str, Any]] = {
    "standard": {"quorum": 0.5, "threshold": "simple", "duration_hours": 72,
                 "membership": "New members are admitted by group vote.", "voting": "One member, one vote; humans only.",
                 "credit": "Credit follows the contribution ledger; authorship order is set in the collaboration agreement.",
                 "money": "Spending from the group wallet needs a vote."},
    "small_team": {"quorum": 1.0, "threshold": "unanimous", "duration_hours": 48,
                   "membership": "All members must agree to admit someone.", "voting": "Everyone must vote; unanimity required.",
                   "credit": "Credit follows the contribution ledger.", "money": "All spending needs everyone's agreement."},
    "open_community": {"quorum": 0.25, "threshold": "two_thirds", "duration_hours": 168,
                       "membership": "Members are admitted by a two-thirds vote.", "voting": "One member, one vote; humans only.",
                       "credit": "Credit follows the contribution ledger.", "money": "Spending needs a two-thirds vote."},
}
RULE_KEYS = ("quorum", "threshold", "duration_hours", "membership", "voting", "credit", "money")

Handler = Callable[[Session, dict[str, Any]], dict[str, Any] | None]
_handlers: dict[str, Handler] = {}


def register_action(action: str, handler: Handler) -> None:
    """`handler(db, proposal_dict)` runs when a vote on `action` passes (proposal_dict has id, group_id, action, payload, ...)."""
    _handlers[action] = handler


def registered_actions() -> list[str]:
    """Actions a proposal may use now: an action registered by a module that is switched off (core.release; e.g.
    escrow's `escrow_fund` while payments are not activated) is not offered and not accepted (third-pass N3)."""
    from agora.core import release

    return sorted(a for a, h in _handlers.items() if release.callable_running(h))


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=utcnow().tzinfo)


def _validate_rules(rules: dict[str, Any]) -> dict[str, Any]:
    out = dict(rules)
    if not 0 <= float(out.get("quorum", 0.5)) <= 1:
        raise BadRequest("quorum must be between 0 and 1")
    if out.get("threshold", "simple") not in THRESHOLDS:
        raise BadRequest(f"threshold must be one of {', '.join(THRESHOLDS)}")
    if not 1 <= int(out.get("duration_hours", 72)) <= 24 * 60:
        raise BadRequest("duration_hours must be between 1 and 1440")
    return out


# ---- charters
def current_charter(db: Session, group_id: str) -> GovCharter | None:
    return db.execute(select(GovCharter).where(GovCharter.group_id == group_id, GovCharter.status == "active")).scalar_one_or_none()


def effective_rules(db: Session, group_id: str) -> dict[str, Any]:
    c = current_charter(db, group_id)
    return dict(c.rules) if c else dict(CHARTER_TEMPLATES["standard"])


def adopt_charter(db: Session, group_id: str, adopted_by: str, template: str = "standard",
                  overrides: dict[str, Any] | None = None) -> GovCharter:
    if template not in CHARTER_TEMPLATES:
        raise BadRequest("unknown charter template")
    rules = _validate_rules({**CHARTER_TEMPLATES[template], **{k: v for k, v in (overrides or {}).items() if k in RULE_KEYS}})
    old = current_charter(db, group_id)
    if old:
        old.status = "superseded"
    ver = (db.execute(select(func.max(GovCharter.version)).where(GovCharter.group_id == group_id)).scalar() or 0) + 1
    c = GovCharter(group_id=group_id, version=ver, template=template, rules=rules, adopted_by=adopted_by)
    db.add(c)
    db.flush()
    events.publish(db, "governance.charter_adopted", {"group_id": group_id, "version": ver})
    return c


def charter_dict(c: GovCharter | None, group_id: str) -> dict[str, Any]:
    if c is None:
        return {"group_id": group_id, "version": 0, "template": "default", "rules": CHARTER_TEMPLATES["standard"], "adopted": False}
    return {"group_id": group_id, "version": c.version, "template": c.template, "rules": c.rules, "adopted": True,
            "adopted_by": c.adopted_by}


def create_charter(db: Session, group_id: str, user_id: str, template: str, overrides: dict[str, Any] | None) -> GovCharter:
    """First charter: a group admin adopts it directly. Later changes go through a `change_charter` vote."""
    groups.require_group_admin(db, group_id, user_id)
    if current_charter(db, group_id):
        raise Conflict("this group already has a charter; propose a change_charter vote")
    return adopt_charter(db, group_id, user_id, template, overrides)


def _h_change_charter(db: Session, p: dict[str, Any]) -> dict[str, Any]:
    pl = p["payload"]
    c = adopt_charter(db, p["group_id"], f"vote:{p['id']}", pl.get("template", "standard"), pl.get("rules"))
    return {"charter_version": c.version}


def _h_admit_member(db: Session, p: dict[str, Any]) -> dict[str, Any]:
    uid = p["payload"].get("user_id")
    if not uid:
        raise BadRequest("payload.user_id required")
    groups.add_member(db, p["group_id"], uid)
    return {"admitted": uid}


def _h_custom(db: Session, p: dict[str, Any]) -> dict[str, Any]:
    return {"note": "recorded; no automatic effect"}


register_action("change_charter", _h_change_charter)
register_action("admit_member", _h_admit_member)
register_action("custom", _h_custom)


# ---- votes
def propose(db: Session, group_id: str, proposer_id: str, action: str, payload: dict[str, Any], title: str) -> GovProposal:
    groups.require_member(db, group_id, proposer_id)
    if action not in registered_actions():
        raise BadRequest(f"unknown action; registered: {', '.join(registered_actions())}")
    if action == "change_charter":
        pl = payload or {}
        _validate_rules({**CHARTER_TEMPLATES.get(pl.get("template", "standard"), {}), **(pl.get("rules") or {})})
    rules = effective_rules(db, group_id)
    eligible = groups.member_ids(db, group_id, humans_only=True)
    p = GovProposal(group_id=group_id, proposer_id=proposer_id, action=action, payload=payload or {}, title=title[:300],
                    rules={"quorum": rules["quorum"], "threshold": rules["threshold"]}, eligible=eligible,
                    closes_at=utcnow() + timedelta(hours=int(rules["duration_hours"])))
    db.add(p)
    db.flush()
    for uid in eligible:
        if uid != proposer_id:
            notify(db, uid, "governance.vote_opened", "Vote opened", title[:200], {"proposal_id": p.id, "group_id": group_id})
    events.publish(db, "governance.proposal_opened", {"proposal_id": p.id, "group_id": group_id, "action": action})
    return p


def get_proposal(db: Session, proposal_id: str) -> GovProposal:
    p = db.get(GovProposal, proposal_id)
    if p is None:
        raise NotFound("proposal not found")
    return p


def cast_vote(db: Session, proposal_id: str, user_id: str, choice: str) -> GovVote:
    p = get_proposal(db, proposal_id)
    groups.require_member(db, p.group_id, user_id)
    if choice not in ("yes", "no", "abstain"):
        raise BadRequest("choice must be yes, no or abstain")
    if p.status != "open" or _aware(p.closes_at) <= utcnow():
        raise Conflict("voting is closed")
    if user_id not in p.eligible:
        raise Forbidden("you were not an eligible voter when this vote opened")
    if db.execute(select(GovVote).where(GovVote.proposal_id == p.id, GovVote.user_id == user_id)).scalar_one_or_none():
        raise Conflict("you already voted")
    v = GovVote(proposal_id=p.id, user_id=user_id, choice=choice)
    db.add(v)
    db.flush()
    if len(_votes(db, p.id)) >= len(p.eligible):
        close_proposal(db, p)
    return v


def _votes(db: Session, proposal_id: str) -> list[GovVote]:
    return list(db.execute(select(GovVote).where(GovVote.proposal_id == proposal_id)).scalars())


def tally(db: Session, p: GovProposal) -> dict[str, Any]:
    votes = [v for v in _votes(db, p.id) if v.user_id in p.eligible]
    yes = sum(v.choice == "yes" for v in votes)
    no = sum(v.choice == "no" for v in votes)
    abstain = sum(v.choice == "abstain" for v in votes)
    n = len(p.eligible)
    quorum_met = n > 0 and len(votes) / n >= float(p.rules.get("quorum", 0.5)) and len(votes) > 0
    thr = p.rules.get("threshold", "simple")
    if thr == "unanimous":
        ok = n > 0 and yes == n
    elif thr == "two_thirds":
        ok = (yes + no) > 0 and yes * 3 >= (yes + no) * 2
    else:
        ok = yes > no
    return {"yes": yes, "no": no, "abstain": abstain, "eligible": n, "voted": len(votes), "quorum_met": quorum_met,
            "threshold": thr, "quorum": p.rules.get("quorum"), "passed": bool(quorum_met and ok)}


def close_proposal(db: Session, p: GovProposal) -> GovProposal:
    if p.status != "open":
        return p
    t = tally(db, p)
    p.result = t
    p.status = "passed" if t["passed"] else ("failed" if t["quorum_met"] else "no_quorum")
    p.closed_at = utcnow()
    db.flush()
    pd = proposal_dict(db, p)
    if t["passed"]:
        handler = _handlers.get(p.action)
        try:
            with db.begin_nested():
                p.handler_result = (handler(db, pd) if handler else None) or {}
        except Exception as exc:
            log.exception("governance handler %s failed", p.action)
            p.handler_result = {"error": type(exc).__name__}
    events.publish(db, "governance.vote_closed", {"proposal_id": p.id, "group_id": p.group_id, "action": p.action,
                                                  "passed": t["passed"]})
    db.flush()
    return p


def close_due_votes(db: Session, now: datetime | None = None) -> list[str]:
    now = now or utcnow()
    due = db.execute(select(GovProposal).where(GovProposal.status == "open")).scalars().all()
    closed = []
    for p in due:
        if _aware(p.closes_at) <= _aware(now):
            close_proposal(db, p)
            closed.append(p.id)
    return closed


def proposal_dict(db: Session, p: GovProposal, viewer_id: str | None = None) -> dict[str, Any]:
    d: dict[str, Any] = {"id": p.id, "group_id": p.group_id, "proposer_id": p.proposer_id, "action": p.action,
                         "payload": p.payload, "title": p.title, "status": p.status, "rules": p.rules,
                         "closes_at": p.closes_at.isoformat(), "result": p.result, "handler_result": p.handler_result}
    if p.status == "open":
        d["tally"] = None  # no running totals while open: avoids bandwagon effects
    if viewer_id:
        mine = db.execute(select(GovVote.choice).where(GovVote.proposal_id == p.id, GovVote.user_id == viewer_id)).scalar_one_or_none()
        d["my_vote"] = mine
    return d


def vote_result(db: Session, proposal_id: str) -> dict[str, Any]:
    p = get_proposal(db, proposal_id)
    return {"proposal_id": p.id, "status": p.status, "passed": p.status == "passed",
            "tally": p.result if p.status != "open" else tally(db, p), "action": p.action, "group_id": p.group_id,
            "payload": dict(p.payload or {})}  # escrow binds `escrow_fund` votes to these exact terms (Kimi C2)
