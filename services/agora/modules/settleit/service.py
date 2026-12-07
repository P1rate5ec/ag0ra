"""Settle It logic: dispute -> claims -> one signed, sealed test -> conflict-checked neutral lab -> sealed result."""
from __future__ import annotations

import hashlib
import json
import logging
import os
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from agora.core import events, groups
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.models import User
from agora.core.notify import notify

from .models import SIClaim, SIDispute, SIResponse, SIResult, SITest

log = logging.getLogger("agora.settleit")
DISCLAIMER = ("Settle It is a structured way to run one agreed test. It declares no winner beyond the criteria both parties "
              "signed in advance. It is not legal advice and not arbitration; there is no betting and no scoreboard.")


def publish_flag() -> bool:
    return os.environ.get("AGORA_FLAG_SETTLEIT_PUBLISH", "0") == "1"


def sha(o: Any) -> str:
    return hashlib.sha256(json.dumps(o, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def get(db: Session, did: str, user_id: str | None = None) -> SIDispute:
    d = db.get(SIDispute, did)
    if d is None:
        raise NotFound("dispute not found")
    if user_id is not None:
        is_party = user_id in (d.party_a_id, d.party_b_id)
        lab_ok = user_id == d.lab_user_id and d.status in ("lab_pending", "running", "resulted")
        if not (is_party or lab_ok):
            raise NotFound("dispute not found")  # no IDOR: outsiders cannot tell it exists
    return d


def require_party(d: SIDispute, user_id: str) -> None:
    if user_id not in (d.party_a_id, d.party_b_id):
        raise Forbidden("only the two parties can do this")


def other(d: SIDispute, user_id: str) -> str:
    return d.party_b_id if user_id == d.party_a_id else d.party_a_id


def _blocked(db: Session, a: str, b: str) -> bool:
    try:
        from agora.modules.moderation import api as mod

        return bool(mod.is_blocked(db, a, b))
    except Exception:  # noqa: BLE001
        return False


def create(db: Session, creator: str, other_id: str, topic: str, source_kind: str, source_ref: str) -> SIDispute:
    if other_id == creator:
        raise BadRequest("pick someone else")
    u = db.get(User, other_id)
    if u is None or u.is_agent or u.status != "active":
        raise BadRequest("the other party must be an active human")
    if _blocked(db, creator, other_id):
        raise Forbidden("you cannot start this with that person")
    if source_kind not in ("feed_thread", "group", "none"):
        raise BadRequest("source_kind must be feed_thread, group or none")
    if source_kind == "group":
        groups.require_member(db, source_ref, creator)
        if not groups.is_member(db, source_ref, other_id):
            raise BadRequest("the other party is not in that group")
    d = SIDispute(topic=topic, party_a_id=creator, party_b_id=other_id, source_kind=source_kind, source_ref=source_ref[:200])
    db.add(d)
    db.flush()
    notify(db, other_id, "settleit.invite", "You were invited to settle a disagreement with a test", topic[:200], {"dispute_id": d.id})
    events.publish(db, "settleit.created", {"dispute_id": d.id})
    return d


def respond_invite(db: Session, d: SIDispute, user_id: str, accept: bool) -> SIDispute:
    if user_id != d.party_b_id:
        raise Forbidden("only the invited party answers an invitation")
    if d.status != "invited":
        raise Conflict("already answered")
    d.status = "negotiating" if accept else "declined"
    db.flush()
    notify(db, d.party_a_id, "settleit.answer", "Your Settle It invitation was " + ("accepted" if accept else "declined"),
           d.topic[:200], {"dispute_id": d.id})
    return d


def claim_of(db: Session, did: str, user_id: str) -> SIClaim | None:
    return db.execute(select(SIClaim).where(SIClaim.dispute_id == did, SIClaim.user_id == user_id)).scalar_one_or_none()


def test_of(db: Session, did: str, version: int) -> SITest | None:
    return db.execute(select(SITest).where(SITest.dispute_id == did, SITest.version == version)).scalar_one_or_none()


def set_claim(db: Session, d: SIDispute, user_id: str, data: dict) -> SIClaim:
    require_party(d, user_id)
    if d.status != "negotiating":
        raise Conflict("claims can only be edited while negotiating")
    cur = test_of(db, d.id, d.current_version) if d.current_version else None
    if cur and cur.signed_by:
        raise Conflict("a signature exists on the current test; propose a new version to change claims")
    c = claim_of(db, d.id, user_id) or SIClaim(dispute_id=d.id, user_id=user_id)
    for k, v in data.items():
        setattr(c, k, v)
    db.add(c)
    db.flush()
    return c


def propose_test(db: Session, d: SIDispute, user_id: str, protocol: str, success: dict[str, str], inconclusive: str) -> SITest:
    require_party(d, user_id)
    if d.status != "negotiating":
        raise Conflict("a test is already sealed or the dispute is not open")
    for uid in (d.party_a_id, d.party_b_id):
        c = claim_of(db, d.id, uid)
        if not c or not (c.claim and c.would_change_mind and c.prediction):
            raise BadRequest("both parties must first state their claim, what would change their mind, and their prediction")
    keys = [k for k in success if k != "inconclusive"]
    if len(keys) < 2 or any(not str(success[k]).strip() for k in keys):
        raise BadRequest("success_criteria needs at least two outcomes, each with a description")
    d.current_version += 1
    t = SITest(dispute_id=d.id, version=d.current_version, proposed_by=user_id, protocol=protocol,
               success_criteria={**{k: str(success[k]) for k in keys}, "inconclusive": inconclusive}, inconclusive_criteria=inconclusive,
               signed_by=[])
    db.add(t)
    db.flush()
    notify(db, other(d, user_id), "settleit.test_proposed", "A test was proposed", d.topic[:200], {"dispute_id": d.id, "version": t.version})
    return t


def sign(db: Session, d: SIDispute, user_id: str, version: int) -> SIDispute:
    require_party(d, user_id)
    if d.status != "negotiating":
        raise Conflict("nothing to sign")
    if version != d.current_version or not version:
        raise Conflict("that is not the current version")
    t = test_of(db, d.id, version)
    assert t is not None
    if user_id not in t.signed_by:
        t.signed_by = [*t.signed_by, user_id]
    if set(t.signed_by) >= {d.party_a_id, d.party_b_id}:
        seal(db, d, t)
    db.flush()
    return d


def seal(db: Session, d: SIDispute, t: SITest) -> None:
    claims = {uid: {"claim": c.claim, "would_change_mind": c.would_change_mind, "prediction": c.prediction}
              for uid in (d.party_a_id, d.party_b_id) if (c := claim_of(db, d.id, uid))}
    payload = {"dispute_id": d.id, "topic": d.topic, "version": t.version, "protocol": t.protocol,
               "success_criteria": t.success_criteria, "claims": claims, "parties": [d.party_a_id, d.party_b_id]}
    d.seal_sha256 = sha(payload)
    try:
        from agora.modules.seal import api as seal_api

        d.seal_id = seal_api.seal_hash(db, d.party_a_id, d.seal_sha256, "settleit_test", {"dispute_id": d.id})["seal_id"]
    except Exception:  # noqa: BLE001
        d.seal_id = None
    d.sealed_version, d.status = t.version, "sealed"
    for uid in (d.party_a_id, d.party_b_id):
        notify(db, uid, "settleit.sealed", "The agreed test is sealed; no changes now", d.topic[:200], {"dispute_id": d.id})
    events.publish(db, "settleit.sealed", {"dispute_id": d.id, "sha256": d.seal_sha256})


def conflicts(db: Session, lab_id: str, a: str, b: str) -> list[str]:
    reasons: list[str] = []
    u = db.get(User, lab_id)
    if u is None or u.is_agent or u.status != "active":
        return ["not an active human"]
    for who, label in ((a, "party A"), (b, "party B")):
        if lab_id == who:
            reasons.append(f"is {label}")
            continue
        if _blocked(db, lab_id, who):
            reasons.append(f"block between lab and {label}")
        try:
            from agora.modules.requests import api as req

            if req.are_connected(db, lab_id, who):
                reasons.append(f"connected to {label}")
        except Exception:  # noqa: BLE001
            log.debug("requests module unavailable")
        shared = {g.id for g in groups.groups_of(db, lab_id)} & {g.id for g in groups.groups_of(db, who)}
        if shared:
            reasons.append(f"shares a group with {label}")
    try:
        from agora.modules.integrations import api as integ

        keys = integ.coauthor_keys(db, lab_id)
        for who, label in ((a, "party A"), (b, "party B")):
            if keys & integ.coauthor_keys(db, who):
                reasons.append(f"shares co-authors with {label}")
    except Exception:  # noqa: BLE001
        log.debug("integrations module unavailable")
    return reasons


def candidates(db: Session, d: SIDispute, limit: int = 10) -> list[dict]:
    t = test_of(db, d.id, d.sealed_version or d.current_version or 0)
    text = f"{d.topic} {t.protocol if t else ''}"
    try:
        from agora.modules.matching import api as matching

        found = matching.search_people(db, text, exclude_user_ids=[d.party_a_id, d.party_b_id], limit=limit * 3)
    except Exception:  # noqa: BLE001
        found = []
    out = []
    for hit in found:
        if not conflicts(db, hit["user_id"], d.party_a_id, d.party_b_id):
            out.append({"user_id": hit["user_id"], "score": hit.get("score"), "why": hit.get("why", "")})
        if len(out) >= limit:
            break
    return out


def propose_lab(db: Session, d: SIDispute, user_id: str, lab_id: str, payment: dict | None) -> SIDispute:
    require_party(d, user_id)
    if d.status != "sealed":
        raise Conflict("seal the agreed test first")
    if d.lab_user_id and d.lab_user_id != lab_id:
        raise Conflict("a lab is already proposed; both parties must decline it first")
    reasons = conflicts(db, lab_id, d.party_a_id, d.party_b_id)
    if reasons:
        raise Conflict("conflict of interest: " + "; ".join(reasons))
    d.lab_user_id, d.lab_proposed_by = lab_id, user_id
    d.lab_approved_by = sorted({*d.lab_approved_by, user_id})
    if payment:
        d.escrow_note = json.dumps({k: payment[k] for k in ("amount_minor", "currency") if k in payment})
    _maybe_ask_lab(db, d)
    db.flush()
    return d


def approve_lab(db: Session, d: SIDispute, user_id: str) -> SIDispute:
    require_party(d, user_id)
    if d.status != "sealed" or not d.lab_user_id:
        raise Conflict("no lab proposed")
    d.lab_approved_by = sorted({*d.lab_approved_by, user_id})
    _maybe_ask_lab(db, d)
    db.flush()
    return d


def reject_lab(db: Session, d: SIDispute, user_id: str) -> SIDispute:
    require_party(d, user_id)
    if d.status not in ("sealed", "lab_pending"):
        raise Conflict("no lab to reject")
    d.lab_user_id, d.lab_proposed_by, d.lab_approved_by, d.status, d.escrow_note = None, None, [], "sealed", ""
    db.flush()
    return d


def _maybe_ask_lab(db: Session, d: SIDispute) -> None:
    if set(d.lab_approved_by) >= {d.party_a_id, d.party_b_id} and d.status == "sealed":
        d.status = "lab_pending"
        notify(db, d.lab_user_id or "", "settleit.lab_request", "You are asked to run a neutral test", d.topic[:200], {"dispute_id": d.id})


def lab_answer(db: Session, d: SIDispute, user_id: str, accept: bool) -> SIDispute:
    if user_id != d.lab_user_id or d.status != "lab_pending":
        raise NotFound("dispute not found")
    if not accept:
        d.lab_user_id, d.lab_proposed_by, d.lab_approved_by, d.status, d.escrow_note = None, None, [], "sealed", ""
        return d
    d.lab_accepted, d.status = True, "running"
    if d.escrow_note:
        _open_escrow(db, d)
    for uid in (d.party_a_id, d.party_b_id):
        notify(db, uid, "settleit.lab_accepted", "The neutral lab accepted", d.topic[:200], {"dispute_id": d.id})
    db.flush()
    return d


def _open_escrow(db: Session, d: SIDispute) -> None:
    """Optional payment: the party who proposed the lab is the buyer. Sandbox only; Agora never holds funds."""
    try:
        pay = json.loads(d.escrow_note)
        from agora.modules.escrow import api as escrow

        deal = escrow.create_deal(db, d.lab_proposed_by or d.party_a_id, d.lab_user_id or "", f"Settle It: {d.topic}"[:200],
                                  [{"amount_minor": int(pay["amount_minor"]), "description": "Run the sealed test and submit the sealed result",
                                    "condition": "both_sign_off"}],
                                  buyer_id=d.lab_proposed_by, purpose="other", currency=pay.get("currency", "USD"))
        d.escrow_deal_id, d.escrow_note = deal["id"], "draft deal created (sandbox)"
    except Exception as exc:  # noqa: BLE001
        d.escrow_note = f"escrow not created: {getattr(exc, 'detail', type(exc).__name__)}"[:300]


def submit_result(db: Session, d: SIDispute, user_id: str, outcome: str, observations: str, data_sha256: str | None) -> SIResult:
    if user_id != d.lab_user_id or d.status != "running":
        raise NotFound("dispute not found")
    t = test_of(db, d.id, d.sealed_version or 0)
    if t is None or outcome not in t.success_criteria:
        raise BadRequest(f"outcome must be one of {sorted((t.success_criteria if t else {}).keys())}")
    body = {"dispute_id": d.id, "outcome": outcome, "observations": observations, "data_sha256": data_sha256, "seal": d.seal_sha256}
    digest = sha(body)
    try:
        from agora.modules.seal import api as seal_api

        seal_id = seal_api.seal_hash(db, user_id, digest, "settleit_result", {"dispute_id": d.id})["seal_id"]
    except Exception:  # noqa: BLE001
        seal_id = None
    r = SIResult(dispute_id=d.id, lab_user_id=user_id, outcome=outcome, observations=observations, data_sha256=data_sha256,
                 sha256=digest, seal_id=seal_id)
    db.add(r)
    d.status = "resulted"
    db.flush()
    for uid in (d.party_a_id, d.party_b_id):
        notify(db, uid, "settleit.result", "The sealed result is in", d.topic[:200], {"dispute_id": d.id})
    events.publish(db, "settleit.resulted", {"dispute_id": d.id, "outcome": outcome})
    return r


def respond(db: Session, d: SIDispute, user_id: str, text: str) -> SIResponse:
    require_party(d, user_id)
    if d.status != "resulted":
        raise Conflict("responses open once the result is in")
    if db.execute(select(SIResponse).where(SIResponse.dispute_id == d.id, SIResponse.user_id == user_id)).scalar_one_or_none():
        raise Conflict("you already added your response")
    r = SIResponse(dispute_id=d.id, user_id=user_id, text=text)
    db.add(r)
    db.flush()
    return r


def consent_publish(db: Session, d: SIDispute, user_id: str, on: bool) -> SIDispute:
    require_party(d, user_id)
    if not publish_flag():
        raise NotFound("feature not enabled")
    s = set(d.publish_consent)
    s.add(user_id) if on else s.discard(user_id)
    d.publish_consent = sorted(s)
    return d


def _name(db: Session, uid: str, public: bool, label: str) -> str:
    if public:
        try:
            from agora.modules.profile import api as profile

            p = profile.persona_for(db, uid)
            if p and p.get("pen_name"):
                return str(p["pen_name"])
        except Exception:  # noqa: BLE001
            log.debug("persona unavailable")
        return label
    u = db.get(User, uid)
    return (u.display_name if u else "") or label


def page(db: Session, d: SIDispute, public: bool = False) -> dict:
    claims = {}
    for uid, label in ((d.party_a_id, "A"), (d.party_b_id, "B")):
        c = claim_of(db, d.id, uid)
        claims[label] = {"name": _name(db, uid, public, f"Party {label}"), "claim": c.claim if c else "",
                         "would_change_mind": c.would_change_mind if c else "", "prediction": c.prediction if c else ""}
    t = test_of(db, d.id, d.sealed_version) if d.sealed_version else None
    res = db.execute(select(SIResult).where(SIResult.dispute_id == d.id)).scalar_one_or_none()
    resp = db.execute(select(SIResponse).where(SIResponse.dispute_id == d.id).order_by(SIResponse.created_at)).scalars().all()
    who = {d.party_a_id: "A", d.party_b_id: "B"}
    return {
        "id": d.id, "topic": d.topic, "status": d.status, "source_kind": d.source_kind, "claims_and_predictions": claims,
        "agreed_test": ({"version": t.version, "protocol": t.protocol, "outcomes": t.success_criteria, "sealed_sha256": d.seal_sha256,
                         "seal_id": d.seal_id} if t else None),
        "result": ({"outcome": res.outcome, "outcome_means": t.success_criteria.get(res.outcome) if t else None,
                    "observations": res.observations, "sha256": res.sha256, "seal_id": res.seal_id} if res else None),
        "responses": [{"party": who.get(r.user_id, "?"), "text": r.text} for r in resp],
        "neutral_lab": {"escrow_deal_id": d.escrow_deal_id} if d.lab_user_id and not public else None,
        "note": "No winner is declared beyond the pre-agreed criteria. " + DISCLAIMER,
    }


def export_for(db: Session, user_id: str) -> dict:
    ds = db.execute(select(SIDispute).where(or_(SIDispute.party_a_id == user_id, SIDispute.party_b_id == user_id,
                                                SIDispute.lab_user_id == user_id))).scalars().all()
    claims = db.execute(select(SIClaim).where(SIClaim.user_id == user_id)).scalars().all()
    resp = db.execute(select(SIResponse).where(SIResponse.user_id == user_id)).scalars().all()
    return {"disputes": [{"id": d.id, "topic": d.topic, "status": d.status,
                          "role": "party" if user_id in (d.party_a_id, d.party_b_id) else "lab"} for d in ds],
            "claims": [{"dispute_id": c.dispute_id, "claim": c.claim, "would_change_mind": c.would_change_mind,
                        "prediction": c.prediction} for c in claims],
            "responses": [{"dispute_id": r.dispute_id, "text": r.text} for r in resp]}


def delete_for(db: Session, user_id: str) -> None:
    """Account deletion: remove personal text; keep sealed hashes. Open disputes are cancelled; ids pseudonymised."""
    for c in db.execute(select(SIClaim).where(SIClaim.user_id == user_id)).scalars():
        c.claim = c.would_change_mind = c.prediction = ""
        c.user_id = "deleted"
    for r in db.execute(select(SIResponse).where(SIResponse.user_id == user_id)).scalars():
        r.text, r.user_id = "", "deleted"
    for d in db.execute(select(SIDispute).where(or_(SIDispute.party_a_id == user_id, SIDispute.party_b_id == user_id,
                                                    SIDispute.lab_user_id == user_id))).scalars():
        if d.status != "resulted":
            d.status = "cancelled"
        for col in ("party_a_id", "party_b_id", "lab_user_id"):
            if getattr(d, col) == user_id:
                setattr(d, col, "deleted")
        d.lab_proposed_by = None if d.lab_proposed_by == user_id else d.lab_proposed_by
        d.publish_consent = [x for x in d.publish_consent if x != user_id]
    db.flush()


