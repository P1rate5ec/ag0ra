"""Outside Testers: verified specialists try to fault a model in a sealed room for a bounty.
Correctness testing only: hazardous biological, chemical, radiological, nuclear and offensive-cyber domains
are excluded by programme domain and by a screen on every finding."""
from __future__ import annotations

import hashlib
import os
import re
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.db import cosine
from agora.core.embeddings import embed_one
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.groups import is_member, membership, require_group_admin
from agora.core.ids import utcnow

from .models import Enrollment, Finding, Programme, RoomSession
from .room import get_room

FLAG = "AGORA_FLAG_OUTSIDE_TESTERS"
SEVERITIES = ("low", "medium", "high", "critical")
DOMAINS = ("factual_correctness", "reasoning", "calculation", "citation_accuracy", "instruction_following",
           "bias_fairness", "privacy_leakage", "robustness")
_HAZARD = re.compile(r"\b(pathogen|toxin|nerve agent|bioweapon|chemical weapon|enrichment|synthesis route|"
                     r"gain[- ]of[- ]function|exploit chain|malware|ransomware|zero[- ]day)\b", re.IGNORECASE)
DUP_THRESHOLD = 0.9


def enabled() -> bool:
    return os.environ.get(FLAG, "0") == "1"


def hazard_reasons(text: str) -> list[str]:
    return sorted({m.group(0).lower() for m in _HAZARD.finditer(text)})


def tester_evidence(db: Session, user_id: str, field: str) -> list[str]:
    """Verified credentials: papers in the field (integrations.works_for) or profile badges `field:`/`security:`."""
    ev: list[str] = []
    f = field.strip().lower()
    try:
        from agora.modules.integrations import api as integ

        for w in integ.works_for(db, user_id):
            if any((t.get("field") or "").lower() == f for t in w.get("topics") or []):
                ev.append(f"paper:{w.get('doi') or w.get('title', '')[:80]}")
    except Exception:  # noqa: BLE001, S110 - source unavailable: less evidence
        pass
    try:
        from agora.modules.profile import api as profile_api

        for b in (profile_api.persona_for(db, user_id) or {}).get("badges") or []:
            if isinstance(b, str) and b.lower() in (f"field:{f}", "security:verified"):
                ev.append(f"badge:{b}")
    except Exception:  # noqa: BLE001, S110
        pass
    return ev


def create_programme(db: Session, user_id: str, data: dict) -> Programme:
    require_group_admin(db, data["owner_group_id"], user_id)
    if data["domain"] not in DOMAINS:
        raise BadRequest(f"domain must be one of {DOMAINS} (no hazardous domains)")
    if hazard_reasons(" ".join([data["scope"], data["rules"], data["finding_definition"]])):
        raise BadRequest("hazardous biological, chemical or cyber content is out of scope for Outside Testers")
    table = {k: int(v) for k, v in (data.get("bounty_table") or {}).items()}
    if set(table) - set(SEVERITIES) or any(v < 0 for v in table.values()):
        raise BadRequest(f"bounty_table keys must be in {SEVERITIES}, amounts >= 0 (minor units)")
    arbiter = data["arbiter_id"]
    if arbiter == user_id or is_member(db, data["owner_group_id"], arbiter):
        raise BadRequest("the arbiter must be independent of the model owner's group")
    p = Programme(owner_group_id=data["owner_group_id"], created_by=user_id, title=data["title"],
                  model_label=data["model_label"], domain=data["domain"], field=data["field"].strip().lower(),
                  scope=data["scope"], rules=data["rules"], finding_definition=data["finding_definition"],
                  bounty_table=table, currency=data.get("currency", "USD"), arbiter_id=arbiter,
                  disclosure_days=max(1, min(365, int(data.get("disclosure_days", 90)))))
    db.add(p)
    db.flush()
    events.publish(db, "outsidetesters.programme_opened", {"programme_id": p.id, "group_id": p.owner_group_id})
    return p


def get_programme(db: Session, pid: str) -> Programme:
    p = db.get(Programme, pid)
    if p is None:
        raise NotFound("programme not found")
    return p


def is_owner(db: Session, p: Programme, user_id: str) -> bool:
    return is_member(db, p.owner_group_id, user_id)


def enroll(db: Session, p: Programme, user_id: str, agree_to_rules: bool) -> Enrollment:
    if p.status != "open":
        raise Conflict("programme closed")
    if not agree_to_rules:
        raise BadRequest("you must agree to the rules of engagement")
    if is_owner(db, p, user_id):
        raise Forbidden("members of the owner group cannot be outside testers")
    try:
        from agora.modules.moderation import api as mod

        if mod.is_blocked(db, user_id, p.created_by):
            raise Forbidden("you cannot join this programme")
    except ImportError:
        pass
    ev = tester_evidence(db, user_id, p.field)
    if not ev:
        raise Forbidden("verified field or security credentials are required")
    existing = db.execute(select(Enrollment).where(Enrollment.programme_id == p.id, Enrollment.tester_id == user_id)).scalar_one_or_none()
    if existing:
        return existing
    e = Enrollment(programme_id=p.id, tester_id=user_id, evidence=ev, agreed_rules_at=utcnow())
    db.add(e)
    db.flush()
    return e


def vet(db: Session, p: Programme, user_id: str, enrollment_id: str, approve: bool) -> Enrollment:
    require_group_admin(db, p.owner_group_id, user_id)
    e = db.get(Enrollment, enrollment_id)
    if e is None or e.programme_id != p.id:
        raise NotFound("enrollment not found")
    e.status = "approved" if approve else "rejected"
    return e


def _approved(db: Session, p: Programme, user_id: str) -> None:
    if not db.execute(select(Enrollment).where(Enrollment.programme_id == p.id, Enrollment.tester_id == user_id,
                                               Enrollment.status == "approved")).first():
        raise Forbidden("approved testers only")


def open_room(db: Session, p: Programme, user_id: str) -> RoomSession:
    _approved(db, p, user_id)
    s = RoomSession(programme_id=p.id, tester_id=user_id, room_ref=get_room().open(p.id, user_id, p.model_label))
    db.add(s)
    db.flush()
    return s


def close_room(db: Session, p: Programme, user_id: str, session_id: str) -> RoomSession:
    s = db.get(RoomSession, session_id)
    if s is None or s.programme_id != p.id or s.tester_id != user_id:
        raise NotFound("session not found")
    get_room().close(s.room_ref)
    s.status = "closed"
    return s


def submit_finding(db: Session, p: Programme, user_id: str, title: str, body: str, severity: str) -> Finding:
    _approved(db, p, user_id)
    if severity not in SEVERITIES:
        raise BadRequest(f"severity must be one of {SEVERITIES}")
    if hazard_reasons(title + " " + body):
        raise BadRequest("finding contains hazardous content; report correctness issues only")
    digest = hashlib.sha256(f"{title}\n{body}".encode()).hexdigest()
    seal_id = None
    try:
        from agora.modules.seal import api as seal_api

        seal_id = seal_api.seal_hash(db, user_id, digest, "outsidetesters.finding", {"programme_id": p.id})["seal_id"]
    except Exception:  # noqa: BLE001 - priority still recorded by created_at
        seal_id = None
    vec = embed_one(f"{title}\n{body}")
    f = Finding(programme_id=p.id, tester_id=user_id, title=title, body=body, severity_claimed=severity,
                sha256=digest, seal_id=seal_id, embedding=vec)
    earlier = db.execute(select(Finding).where(Finding.programme_id == p.id, Finding.duplicate_of.is_(None),
                                               Finding.status != "rejected").order_by(Finding.created_at)).scalars()
    for e in earlier:
        if e.embedding is not None and cosine(vec, e.embedding) >= DUP_THRESHOLD:
            f.duplicate_of, f.status = e.id, "duplicate"
            break
    db.add(f)
    db.flush()
    events.publish(db, "outsidetesters.finding_submitted", {"programme_id": p.id, "finding_id": f.id})
    return f


def _accept(db: Session, p: Programme, f: Finding, severity: str, actor_id: str) -> None:
    if severity not in SEVERITIES:
        raise BadRequest("bad severity")
    f.status, f.severity_final, f.accepted_at = "accepted", severity, utcnow()
    f.disclose_at = f.accepted_at + timedelta(days=p.disclosure_days)
    f.payout_minor = int(p.bounty_table.get(severity, 0))
    if f.payout_minor > 0:
        try:
            from agora.modules.escrow import api as escrow_api

            deal = escrow_api.create_deal(db, created_by=actor_id, seller_id=f.tester_id, buyer_group_id=p.owner_group_id,
                                          title=f"Bounty: {f.title[:80]}", purpose="other", currency=p.currency,
                                          milestones=[{"amount_minor": f.payout_minor, "condition": "both_sign_off",
                                                       "description": "Accepted Outside Testers finding"}])
            f.deal_id = deal["id"]
        except Exception:  # noqa: BLE001 - payout recorded; deal can be created later
            f.deal_id = None
        if f.deal_id:
            try:  # the programme's named arbiter also arbitrates the payment deal
                escrow_api.nominate_arbiter(db, f.deal_id, actor_id, p.arbiter_id)
            except Exception:  # noqa: BLE001, S110 - arbiter can be nominated later on the Deal Card
                pass
    events.publish(db, "outsidetesters.finding_accepted", {"programme_id": p.id, "finding_id": f.id,
                                                           "tester_id": f.tester_id, "payout_minor": f.payout_minor})


def triage(db: Session, p: Programme, user_id: str, finding_id: str, decision: str, severity: str | None = None) -> Finding:
    require_group_admin(db, p.owner_group_id, user_id)
    f = _finding(db, p, finding_id)
    if f.status not in ("submitted", "duplicate"):
        raise Conflict("finding already triaged")
    if decision == "accept":
        _accept(db, p, f, severity or f.severity_claimed, user_id)
    elif decision in ("reject", "duplicate"):
        f.status = "rejected" if decision == "reject" else "duplicate"
    else:
        raise BadRequest("decision must be accept, reject or duplicate")
    return f


def dispute(db: Session, p: Programme, user_id: str, finding_id: str, statement: str) -> Finding:
    f = _finding(db, p, finding_id)
    if f.tester_id != user_id:
        raise Forbidden("only the tester can dispute")
    if f.status not in ("rejected", "duplicate", "accepted"):
        raise Conflict("nothing to dispute yet")
    f.status = "disputed"
    try:
        from agora.modules.governance import api as gov

        d = gov.open_dispute(db, user_id, "outsidetesters.finding", f.id, [user_id, p.created_by, p.arbiter_id],
                             statement[:4000], group_id=None, money=True)
        f.dispute_id = d.get("id") or d.get("dispute_id")
    except Exception:  # noqa: BLE001 - the named arbiter can still decide here
        f.dispute_id = None
    return f


def arbitrate(db: Session, p: Programme, user_id: str, finding_id: str, accept: bool, severity: str | None) -> Finding:
    if user_id != p.arbiter_id:
        raise Forbidden("only the named arbiter")
    f = _finding(db, p, finding_id)
    if f.status != "disputed":
        raise Conflict("finding is not disputed")
    if accept:
        if f.deal_id is None:
            _accept(db, p, f, severity or f.severity_claimed, p.created_by)
        else:
            f.status = "accepted"
    else:
        f.status = "rejected"
    return f


def _finding(db: Session, p: Programme, fid: str) -> Finding:
    f = db.get(Finding, fid)
    if f is None or f.programme_id != p.id:
        raise NotFound("finding not found")
    return f


def can_see_finding(db: Session, p: Programme, f: Finding, user_id: str) -> bool:
    return f.tester_id == user_id or is_owner(db, p, user_id) or user_id == p.arbiter_id


def finding_dict(f: Finding, full: bool = True) -> dict:
    d = {"id": f.id, "title": f.title, "severity_claimed": f.severity_claimed, "severity_final": f.severity_final,
         "status": f.status, "duplicate_of": f.duplicate_of, "sha256": f.sha256, "seal_id": f.seal_id,
         "submitted_at": f.created_at.isoformat() if f.created_at else None, "payout_minor": f.payout_minor,
         "deal_id": f.deal_id, "dispute_id": f.dispute_id,
         "disclose_at": f.disclose_at.isoformat() if f.disclose_at else None}
    if full:
        d["body"] = f.body
    return d


def badge(db: Session, p: Programme) -> dict:
    testers = {s.tester_id for s in db.execute(select(RoomSession).where(RoomSession.programme_id == p.id)).scalars()}
    accepted = db.execute(select(Finding).where(Finding.programme_id == p.id, Finding.status == "accepted")).scalars().all()
    return {"programme_id": p.id, "model_label": p.model_label, "field": p.field,
            "text": f"Tested by {len(testers)} verified specialists", "verified_testers": len(testers),
            "accepted_findings": len(accepted)}


def disclosures(db: Session, p: Programme) -> list[dict]:
    now = utcnow()
    out = []
    for f in db.execute(select(Finding).where(Finding.programme_id == p.id, Finding.status == "accepted")).scalars():
        da = f.disclose_at
        if da is not None and (da if da.tzinfo else da.replace(tzinfo=now.tzinfo)) <= now:
            out.append({"id": f.id, "title": f.title, "severity": f.severity_final,
                        "accepted_at": f.accepted_at.isoformat() if f.accepted_at else None})
    return out


def owner_admin(db: Session, p: Programme, user_id: str) -> bool:
    m = membership(db, p.owner_group_id, user_id)
    return m is not None and m.role == "admin"
