"""Blind Validation: an AI team pays a real lab to test its prediction; prediction and result stay sealed from
each other until both are in, then open together.

Payment rule (stated everywhere): the lab is paid on VALID SUBMISSION of a result that follows the agreed protocol,
never on whether the prediction was right. Mechanically the escrow milestone's check is "the prediction seal is
released", which happens exactly when a valid result arrives and both seals open together.
"""
from __future__ import annotations

import base64
import binascii
import json
import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.ids import utcnow

from .models import BvStudy

log = logging.getLogger("agora.blindvalidation")
PAYMENT_RULE = ("The lab is paid when it submits a valid result that follows the agreed protocol, never on whether "
                "the prediction was right.")


def _seal():
    from agora.modules.seal import api as seal

    return seal


def _escrow():
    from agora.modules.escrow import api as escrow

    return escrow


def _b64(data: str) -> bytes:
    try:
        raw = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise BadRequest("payload must be base64") from exc
    if not 1 <= len(raw) <= 1_000_000:
        raise BadRequest("payload must be 1 byte to 1 MB")
    return raw


def get_study(db: Session, study_id: str, user_id: str | None = None) -> BvStudy:
    s = db.get(BvStudy, study_id)
    if s is None or (user_id is not None and user_id not in (s.team_id, s.lab_id)):
        raise NotFound("study not found")
    return s


def _role(s: BvStudy, user_id: str) -> str:
    return "team" if user_id == s.team_id else "lab"


def _expect(s: BvStudy, *states: str) -> None:
    if s.state not in states:
        raise Conflict(f"study is {s.state}; expected {' or '.join(states)}")


def create(db: Session, team_id: str, title: str, field: str, price_minor: int, currency: str = "USD",
           result_deadline: datetime | None = None) -> BvStudy:
    if price_minor <= 0:
        raise BadRequest("price must be positive")
    dl = result_deadline if (result_deadline is None or result_deadline.tzinfo) else result_deadline.replace(tzinfo=UTC)
    s = BvStudy(team_id=team_id, title=title[:200], field=field[:100], price_minor=price_minor,
                currency=currency.upper(), result_deadline=dl)
    db.add(s)
    db.flush()
    _emit(db, s, "created")
    return s


def seal_prediction(db: Session, study_id: str, team_id: str, payload_b64: str) -> BvStudy:
    s = get_study(db, study_id, team_id)
    if team_id != s.team_id:
        raise Forbidden("only the team seals the prediction")
    _expect(s, "draft")
    seal = _seal().seal_payload(db, team_id, _b64(payload_b64), "blindvalidation_prediction", {"study_id": s.id},
                                store_ciphertext=True, release_policy={"type": "all_of", "approvers": [team_id]})
    s.prediction_seal_id, s.state = seal["seal_id"], "prediction_sealed"
    _emit(db, s, "prediction_sealed")
    return s


def lab_conflicts(db: Session, team_id: str, lab_id: str) -> list[str]:
    if lab_id == team_id:
        return ["is the team"]
    out: list[str] = []
    try:
        from agora.modules.moderation import api as moderation

        if moderation.is_blocked(db, team_id, lab_id):
            out.append("blocked relationship")
    except ImportError:
        pass
    try:
        from agora.modules.requests import api as requests_api

        if requests_api.are_connected(db, team_id, lab_id):
            out.append("connected to the team")
    except ImportError:
        pass
    from agora.core.models import GroupMember

    def groups(uid: str) -> set[str]:
        return set(db.execute(select(GroupMember.group_id).where(GroupMember.user_id == uid)).scalars())

    if groups(team_id) & groups(lab_id):
        out.append("shares a group with the team")
    try:
        from agora.modules.integrations import api as integrations

        a, b = set(integrations.coauthor_keys(db, team_id) or ()), set(integrations.coauthor_keys(db, lab_id) or ())
        if a & b:
            out.append("shares co-authors with the team")
    except ImportError:
        pass
    return out


def invite_lab(db: Session, study_id: str, team_id: str, lab_id: str) -> BvStudy:
    s = get_study(db, study_id, team_id)
    if team_id != s.team_id:
        raise Forbidden("only the team invites a lab")
    _expect(s, "prediction_sealed", "lab_invited")
    ties = lab_conflicts(db, team_id, lab_id)
    if ties:
        raise BadRequest("this lab is not at arm's length: " + "; ".join(ties))
    s.lab_id, s.state = lab_id, "lab_invited"
    _notify(db, lab_id, "Invitation to run a blind validation", s)
    _emit(db, s, "lab_invited")
    return s


def lab_accept(db: Session, study_id: str, lab_id: str) -> BvStudy:
    s = get_study(db, study_id, lab_id)
    if lab_id != s.lab_id:
        raise Forbidden("only the invited lab accepts")
    if s.state == "lab_accepted":
        return s
    _expect(s, "lab_invited")
    s.state = "lab_accepted"
    _emit(db, s, "lab_accepted")
    return s


def seal_protocol(db: Session, study_id: str, team_id: str, payload_b64: str) -> BvStudy:
    s = get_study(db, study_id, team_id)
    if team_id != s.team_id:
        raise Forbidden("only the team proposes the protocol")
    _expect(s, "lab_accepted", "protocol_sealed")
    seal = _seal().seal_payload(db, team_id, _b64(payload_b64), "blindvalidation_protocol", {"study_id": s.id},
                                store_ciphertext=True)
    s.protocol_seal_id, s.protocol_sha256, s.state = seal["seal_id"], seal["sha256"], "protocol_sealed"
    _emit(db, s, "protocol_sealed")
    return s


def protocol_text(db: Session, study_id: str, user_id: str) -> bytes:
    """Both parties read the protocol (never the prediction)."""
    s = get_study(db, study_id, user_id)
    if not s.protocol_seal_id:
        raise NotFound("no protocol yet")
    return _seal().owner_payload(db, s.protocol_seal_id, s.team_id) or b""


def agree_protocol(db: Session, study_id: str, lab_id: str) -> BvStudy:
    """Lab agrees to the sealed protocol; the escrow deal (team pays lab) is created and the lab signs it."""
    s = get_study(db, study_id, lab_id)
    if lab_id != s.lab_id:
        raise Forbidden("only the lab agrees the protocol")
    if s.state == "protocol_agreed":
        return s
    _expect(s, "protocol_sealed")
    escrow = _escrow()
    card = {"deliverable": f"Result of the experiment run under protocol sha256 {s.protocol_sha256}",
            "check": {"kind": "valid_result_submitted", "rule": PAYMENT_RULE}}
    if s.result_deadline:
        card["delivery_deadline"] = s.result_deadline.isoformat()
    deal = escrow.create_deal(db, s.team_id, lab_id, f"Blind Validation: {s.title}",
                              [{"amount_minor": s.price_minor, "description": PAYMENT_RULE,
                                "condition": "seal_unsealed", "params": {"seal_id": s.prediction_seal_id}}],
                              buyer_id=s.team_id, purpose="replication_bounty", currency=s.currency, card=card)
    s.deal_id, s.milestone_id = deal["id"], deal["milestones"][0]["id"]
    escrow.propose(db, s.deal_id, s.team_id)
    escrow.sign(db, s.deal_id, lab_id)
    s.state = "protocol_agreed"
    _emit(db, s, "protocol_agreed")
    return s


def fund(db: Session, study_id: str, team_id: str) -> dict:
    s = get_study(db, study_id, team_id)
    if team_id != s.team_id:
        raise Forbidden("only the team funds")
    _expect(s, "protocol_agreed")
    escrow = _escrow()
    escrow.sign(db, s.deal_id, team_id)
    return escrow.fund(db, s.deal_id, team_id, idem_key=f"bv:{s.id}")


def submit_result(db: Session, study_id: str, lab_id: str, payload_b64: str, protocol_sha256: str) -> BvStudy:
    """Lab submits its sealed result without having seen the prediction. A valid submission opens both seals
    together and releases payment, whatever the result says."""
    s = get_study(db, study_id, lab_id)
    if lab_id != s.lab_id:
        raise Forbidden("only the lab submits the result")
    if s.state == "opened":
        return s
    _expect(s, "protocol_agreed")
    escrow = _escrow()
    if escrow.deal_status(db, s.deal_id)["state"] not in ("funded", "in_progress"):
        raise Conflict("the study must be funded before the result is submitted")
    if protocol_sha256.lower() != s.protocol_sha256:
        raise BadRequest("the result must name the agreed protocol's sha256")
    if s.result_deadline and utcnow() > (s.result_deadline if s.result_deadline.tzinfo
                                         else s.result_deadline.replace(tzinfo=UTC)):
        raise Conflict("the result deadline has passed")
    seal = _seal().seal_payload(db, lab_id, _b64(payload_b64), "blindvalidation_result", {"study_id": s.id},
                                store_ciphertext=True,
                                release_policy={"type": "all_of", "approvers": [lab_id, s.team_id]})
    s.result_seal_id = seal["seal_id"]
    escrow.deliver(db, s.deal_id, s.milestone_id, lab_id, [seal["sha256"]], s.result_seal_id, "sealed result")
    _open_together(db, s)
    return s


def _open_together(db: Session, s: BvStudy) -> None:
    seal, escrow = _seal(), _escrow()
    sp = db.begin_nested()
    try:
        seal.approve_release(db, s.prediction_seal_id, s.team_id)
        seal.approve_release(db, s.result_seal_id, s.lab_id)
        seal.approve_release(db, s.result_seal_id, s.team_id)
        if not (seal.is_released(db, s.prediction_seal_id) and seal.is_released(db, s.result_seal_id)):
            raise RuntimeError("seals did not both release")
        sp.commit()
    except Exception:
        sp.rollback()
        raise
    s.opened_at, s.state = utcnow(), "opened"
    escrow.release_on_check(db, s.deal_id, s.milestone_id, None)  # paid for a valid submission
    outcome = {"study_id": s.id, "prediction_seal_id": s.prediction_seal_id, "result_seal_id": s.result_seal_id,
               "protocol_sha256": s.protocol_sha256, "deal_id": s.deal_id, "opened_at": s.opened_at.isoformat(),
               "payment_rule": PAYMENT_RULE}
    rec = seal.seal_payload(db, s.team_id, json.dumps(outcome, sort_keys=True).encode(), "blindvalidation_outcome",
                            {"study_id": s.id}, store_ciphertext=True)
    s.outcome_seal_id = rec["seal_id"]
    db.flush()
    for uid in (s.team_id, s.lab_id):
        _notify(db, uid, "Blind validation opened: prediction and result are both visible", s)
    _emit(db, s, "opened")


def opened_payloads(db: Session, study_id: str, user_id: str) -> dict:
    s = get_study(db, study_id, user_id)
    if s.state != "opened":
        raise Conflict("nothing opens until both the prediction and the result are in")
    seal = _seal()
    return {"prediction_b64": base64.b64encode(seal.release_payload(db, s.prediction_seal_id) or b"").decode(),
            "result_b64": base64.b64encode(seal.release_payload(db, s.result_seal_id) or b"").decode()}


def consent_publish(db: Session, study_id: str, user_id: str) -> BvStudy:
    s = get_study(db, study_id, user_id)
    _expect(s, "opened")
    s.publish_consent = {**(s.publish_consent or {}), _role(s, user_id): True}
    if s.publish_consent.get("team") and s.publish_consent.get("lab") and not s.published:
        s.published = True
        _emit(db, s, "published")
    return s


def public_record(db: Session, study_id: str) -> dict:
    s = db.get(BvStudy, study_id)
    if s is None or not s.published:
        raise NotFound("not published")
    return {**to_dict(s, None), **opened_payloads(db, study_id, s.team_id)}


def to_dict(s: BvStudy, viewer_id: str | None) -> dict[str, Any]:
    return {"id": s.id, "title": s.title, "field": s.field, "state": s.state, "team_id": s.team_id,
            "lab_id": s.lab_id, "price_minor": s.price_minor, "currency": s.currency, "deal_id": s.deal_id,
            "prediction_seal_id": s.prediction_seal_id, "protocol_seal_id": s.protocol_seal_id,
            "protocol_sha256": s.protocol_sha256, "result_seal_id": s.result_seal_id,
            "outcome_seal_id": s.outcome_seal_id, "opened_at": s.opened_at.isoformat() if s.opened_at else None,
            "published": s.published, "your_role": _role(s, viewer_id) if viewer_id else None,
            "payment_rule": PAYMENT_RULE}


def _emit(db: Session, s: BvStudy, fact: str) -> None:
    events.publish(db, f"blindvalidation.{fact}", {"study_id": s.id, "team_id": s.team_id, "lab_id": s.lab_id,
                                                   "state": s.state})


def _notify(db: Session, user_id: str | None, title: str, s: BvStudy) -> None:
    if not user_id:
        return
    try:
        from agora.core.notify import notify

        notify(db, user_id, "blindvalidation", title, s.title, {"study_id": s.id})
    except Exception:
        log.exception("notify failed")


def delete_user_data(db: Session, user_id: str) -> None:
    for s in db.execute(select(BvStudy).where(or_(BvStudy.team_id == user_id, BvStudy.lab_id == user_id))).scalars():
        if s.state not in ("opened",) and s.team_id == user_id:
            s.state = "cancelled"
        s.title = "[deleted]"
    db.flush()
