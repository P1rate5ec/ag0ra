"""Releases, refunds and disputes. Card money moves only at the partner; crypto needs 2 of 3 signatures."""
from __future__ import annotations

import json
import logging
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound

from . import compliance, money, payout
from .killswitch import require_payments_open
from .models import EscrowDeal, EscrowDispute, EscrowMilestone
from .providers import build_spend, can_spend, get_psbt_coordinator, required_cosigners
from .service import _expect, _notify, already_done, get_deal, get_milestone, milestones, record, require_role

log = logging.getLogger("agora.escrow")
SETTLED = ("released", "refunded", "split")


# --- milestone evidence ----------------------------------------------------------------------------
def condition_met(db: Session, ms: EscrowMilestone) -> tuple[bool, str]:
    ev, params = ms.evidence or {}, ms.condition_params or {}
    if ms.state not in ("delivered", "releasing"):
        return False, "not delivered"
    if ms.condition == "hash_match":
        ok = params.get("sha256", "").lower() in ev.get("sha256", [])
        return ok, "delivered file hash matches" if ok else "no delivered file matches the agreed SHA-256"
    if ms.condition == "seal_unsealed":
        seal_id = params.get("seal_id") or ev.get("seal_id")
        try:
            from agora.modules.seal import api as seal
        except ImportError:
            return False, "sealing service unavailable"
        if seal.get_seal(db, seal_id) is None:
            return False, "seal not found"
        ok = bool(seal.is_released(db, seal_id))
        return ok, "sealed result is unsealed" if ok else "sealed result not yet unsealed"
    if ms.condition in ("referee_check", "score_threshold"):
        from .rules import automatic_check

        return automatic_check(db, ms)
    if ms.condition == "deadline":
        delivered = ev.get("delivered_at")
        return bool(delivered), "delivered before the deadline"
    return bool(ev.get("seller_signoff")), "seller signed off; buyer approval completes it"


def verify_delivery_payload(db: Session, deal_id: str, milestone_id: str, user_id: str, payload: bytes) -> bool:
    """Buyer can check a sealed payload against the referenced seal."""
    deal = get_deal(db, deal_id)
    require_role(db, deal, user_id)
    ms = get_milestone(db, deal, milestone_id)
    seal_id = (ms.condition_params or {}).get("seal_id") or (ms.evidence or {}).get("seal_id")
    if not seal_id:
        raise BadRequest("no seal referenced")
    try:
        from agora.modules.seal import api as seal
    except ImportError as exc:
        raise Conflict("sealing service unavailable") from exc
    return bool(seal.verify_payload(db, seal_id, payload))


# --- release ---------------------------------------------------------------------------------------
def approve_release(db: Session, deal_id: str, milestone_id: str, user_id: str,
                    idem_key: str | None = None) -> EscrowMilestone:
    """Buyer approves a delivered milestone. Card: the milestone is claimed ('releasing') and the partner transfer
    runs after commit with the server key `release:{milestone_id}`. Crypto: PSBT, buyer signs, waits for seller.
    `idem_key` (client Idempotency-Key) only dedupes the request; it never reaches the provider."""
    require_payments_open(db)
    deal = get_deal(db, deal_id)
    require_role(db, deal, user_id, "buyer")
    deal = payout.lock_deal(db, deal.id)  # serialises concurrent approvals of this deal
    ms = get_milestone(db, deal, milestone_id)
    if ms.state in ("released", "releasing") or already_done(db, deal.id, idem_key):
        return ms
    _expect(deal, "in_progress")
    if deal.rail == "card" and compliance.kyc_required(deal) and not deal.kyc_cleared:
        raise Conflict("the payment partner's identity check is still pending")
    ok, why = condition_met(db, ms)
    if not ok:
        raise Conflict(f"acceptance condition not met: {why}")
    ms.evidence = {**(ms.evidence or {}), "buyer_signoff": True}
    br = money.release_breakdown(ms.amount_minor, deal.fee_bps)
    if payout.is_card(deal):
        claimed = payout.claim(db, deal, ms, ("delivered",), amounts=br, outcome="release", final_state="released",
                               ops=[payout.op("release", f"release:{ms.id}", br["gross"], "ref", fee=br["fee"])],
                               event="milestone_released", actor=user_id, event_data=br)
        if claimed:
            record(db, deal, user_id, "release_approved", None, idem_key=idem_key or f"approve:{ms.id}",
                   milestone_id=ms.id)
        return ms
    key = idem_key or f"release:{ms.id}"
    coord = get_psbt_coordinator()
    pid = _build(deal, {"seller": br["seller_net"], "agora_fee": br["fee"]})
    ms.payout, ms.state = {**br, "psbt_id": pid, "outcome": "release"}, "releasing"
    if getattr(coord, "needs_wallet_signatures", False):
        # real PSBTs: the buyer's approval is recorded; the buyer then signs the PSBT in their own wallet (/cosign)
        record(db, deal, user_id, "spend_prepared", None, idem_key=key, milestone_id=ms.id, reason="release")
    else:
        coord.add_signature(pid, "buyer")
        record(db, deal, user_id, "release_signed", None, idem_key=key, milestone_id=ms.id, role="buyer")
    _maybe_finish(db, deal, user_id)
    return ms


def _build(deal: EscrowDeal, outputs: dict[str, int]) -> str:
    try:
        return build_spend(deal, outputs)
    except ValueError as exc:  # psbt.SpendError: no payout address, not enough confirmed funds, ...
        raise Conflict(f"cannot prepare the crypto spend: {exc}") from exc


def spend_for_signing(db: Session, deal_id: str, milestone_id: str, user_id: str) -> dict:
    """The pending spend of a milestone, as a PSBT for the caller's own wallet to sign (parties and arbiter)."""
    from .dealcard import viewer_role

    deal = get_deal(db, deal_id)
    viewer_role(db, deal, user_id)
    ms = get_milestone(db, deal, milestone_id)
    pid = (ms.payout or {}).get("psbt_id")
    if not pid:
        raise Conflict("nothing to sign")
    coord = get_psbt_coordinator()
    from .service import key_mode

    out = {"psbt_id": pid, "psbt": coord.psbt(pid), "outcome": ms.payout["outcome"],
           "needs": sorted(required_cosigners(ms.payout["outcome"], key_mode(deal))),
           "signed": sorted(coord.signers(pid)), "txid": ms.payout.get("txid")}
    if hasattr(coord, "summary"):
        out["summary"] = coord.summary(pid)
    return out


def cosign(db: Session, deal_id: str, milestone_id: str, user_id: str,
           signed_psbt: str | None = None) -> EscrowMilestone:
    """A party adds its signature (from its own wallet) to a pending crypto spend for this milestone.

    With the real coordinator `signed_psbt` is required and every signature in it is verified."""
    require_payments_open(db)
    from .dealcard import viewer_role
    from .service import key_mode

    deal = get_deal(db, deal_id)
    role = viewer_role(db, deal, user_id)
    deal = payout.lock_deal(db, deal.id)
    mode = key_mode(deal)
    if role == "arbiter" and (mode != "arbiter" or (deal.meta.get("arbiter") or {}).get("status") != "accepted"):
        raise Forbidden("your signature is not part of this spend")
    ms = get_milestone(db, deal, milestone_id)
    if ms.state in SETTLED:
        return ms
    pid = (ms.payout or {}).get("psbt_id")
    if not pid:
        raise Conflict("nothing to sign")
    needed = required_cosigners(ms.payout["outcome"], mode)
    if role not in needed:
        raise Forbidden("your signature is not part of this spend")
    coord = get_psbt_coordinator()
    try:
        coord.add_signature(pid, role, signed_psbt)
    except ValueError as exc:  # psbt.SpendError: wrong transaction, missing or invalid signature
        raise BadRequest(str(exc)) from exc
    sigs = coord.signers(pid)
    if needed <= sigs and can_spend(sigs, mode):
        try:
            txid = coord.finalize(pid)
        except RuntimeError as exc:  # chain.BroadcastRejected / node errors: nothing was spent
            raise Conflict(f"the network refused the transaction: {exc}") from exc
        final = {"release": "released", "dispute_seller_wins": "split", "dispute_buyer_wins": "split",
                 "check_release": "released", "timeout_release": "released", "timeout_refund": "refunded"}
        ms.state = final.get(ms.payout["outcome"], "released")
        if ms.state == "split" and not ms.payout.get("seller_net"):
            ms.state = "refunded"
        ms.payout = {**ms.payout, "txid": txid, "signers": sorted(sigs)}
        record(db, deal, user_id, "milestone_settled", None, milestone_id=ms.id, txid=txid)
        _maybe_finish(db, deal, user_id)
    return ms


def _transfer_titles(db: Session, deal: EscrowDeal) -> None:
    """Final release: tell ipregistry the licensed records moved seller -> buyer. Never blocks the money state."""
    import os

    try:
        if os.environ.get("AGORA_FLAG_IP_TITLES", "0") != "1":
            return
        lic = ((deal.meta or {}).get("card") or {}).get("licence") or {}
        ids = lic.get("ipregistry_record_ids") or []
        if not ids or not lic.get("terms"):
            return
        from agora.modules.ipregistry import api as ipregistry
    except Exception:  # noqa: BLE001 - module missing or malformed card: skip silently
        return
    for rid in ids:
        try:
            with db.begin_nested():
                terms = ipregistry.active_terms(db, rid)
                ipregistry.record_transfer(db, rid, deal.seller_id, deal.buyer_id, deal.id,
                                           (terms or {}).get("id"))
        except Exception:  # noqa: BLE001 - registry trouble must not touch the money transition
            log.warning("ipregistry transfer skipped for deal %s", deal.id)


def _maybe_finish(db: Session, deal: EscrowDeal, actor: str | None) -> None:
    ms_all = milestones(db, deal.id)
    if not all(m.state in SETTLED for m in ms_all):
        return
    if deal.state == "in_progress" and all(m.state == "released" for m in ms_all):
        deal.outcome = "released"
        record(db, deal, actor, "released", "released")
        _transfer_titles(db, deal)
    if deal.state in ("funded", "in_progress"):  # time-outs refunded some or all milestones
        deal.outcome = "refunded" if all(m.state == "refunded" for m in ms_all) else "mixed"
        record(db, deal, actor, "settled", "released" if deal.outcome == "mixed" else "refunded")
        record(db, deal, actor, "closed", "closed", outcome=deal.outcome)
        return
    if deal.state in ("released", "disputed", "settling"):  # settling: a returned payout was paid again (C4)
        deal.outcome = deal.outcome or "resolved"
        record(db, deal, actor, "closed", "closed", outcome=deal.outcome)


# --- disputes --------------------------------------------------------------------------------------
def _governance() -> Any:
    """Lazy import of governance.api; raises ImportError when the module is absent (tests patch this)."""
    from agora.modules.governance import api as governance

    return governance


def open_dispute(db: Session, deal_id: str, user_id: str, statement: str) -> dict:
    deal = get_deal(db, deal_id)
    require_role(db, deal, user_id)
    if deal.state == "disputed":
        return {"deal_id": deal.id, "dispute_id": deal.dispute_id, "state": deal.state}
    _expect(deal, "funded", "in_progress")
    parties = [p for p in (deal.buyer_id, deal.seller_id) if p]
    dispute_id, via = None, "local"
    arb = (deal.meta or {}).get("arbiter") or {}
    if arb.get("status") == "accepted":  # the named arbiter decides; governance ladder is the fallback only
        local = EscrowDispute(deal_id=deal.id, opened_by=user_id, statement=statement[:5000],
                              mediator_id=arb["user_id"])
        db.add(local)
        db.flush()
        deal.dispute_id = local.id
        record(db, deal, user_id, "disputed", "disputed", dispute_id=local.id, via="arbiter")
        for p in [*parties, arb["user_id"]]:
            _notify(db, p, "escrow_disputed", "An escrow deal is in dispute", deal)
        return {"deal_id": deal.id, "dispute_id": local.id, "via": "arbiter", "state": deal.state}
    try:
        governance = _governance()
        try:
            res = governance.open_dispute(db, user_id, "escrow_deal", deal.id, parties, statement[:5000], money=True)
        except TypeError:  # older signature without the money flag
            res = governance.open_dispute(db, user_id, "escrow_deal", deal.id, parties, statement[:5000])
        dispute_id, via = (res or {}).get("id") or (res or {}).get("dispute_id"), "governance"
    except ImportError:
        pass
    except Exception:
        log.exception("governance.open_dispute failed; using local dispute record")
    if not dispute_id:
        local = EscrowDispute(deal_id=deal.id, opened_by=user_id, statement=statement[:5000])
        db.add(local)
        db.flush()
        dispute_id, via = local.id, "local"
    deal.dispute_id = dispute_id
    record(db, deal, user_id, "disputed", "disputed", dispute_id=dispute_id, via=via)
    for p in parties:
        _notify(db, p, "escrow_disputed", "An escrow deal is in dispute", deal)
    return {"deal_id": deal.id, "dispute_id": dispute_id, "via": via, "state": deal.state}


def assign_mediator(db: Session, dispute_id: str, mediator_id: str, moderator_id: str) -> EscrowDispute:
    d = db.get(EscrowDispute, dispute_id)
    if d is None:
        raise NotFound("dispute not found")
    deal = get_deal(db, d.deal_id)
    if mediator_id in (deal.buyer_id, deal.seller_id):
        raise BadRequest("a party cannot mediate its own dispute")
    d.mediator_id = mediator_id
    record(db, deal, moderator_id, "mediator_assigned", None, dispute_id=d.id, mediator_id=mediator_id)
    return d


def resolve_local(db: Session, dispute_id: str, user_id: str, is_moderator: bool, buyer_bps: int,
                  seller_bps: int) -> dict:
    """Mediator/moderator decision on a local dispute. Only an OPEN dispute of a deal still in dispute can be
    resolved, exactly once (conditional update; audit M11)."""
    d = db.get(EscrowDispute, dispute_id)
    if d is None:
        raise NotFound("dispute not found")
    if not (is_moderator or user_id == d.mediator_id):
        raise Forbidden("only the assigned mediator or a moderator can resolve")
    try:
        deal = payout.lock_deal(db, dispute_id=d.id)
    except NotFound as exc:
        raise Conflict("this dispute has no deal in dispute") from exc
    db.refresh(d)
    if d.status != "open":
        raise Conflict(f"this dispute is already {d.status}")
    if deal.state != "disputed":
        raise Conflict(f"deal is {deal.state}; expected disputed")
    split = {"buyer_bps": buyer_bps, "seller_bps": seller_bps}
    res = db.execute(update(EscrowDispute).where(EscrowDispute.id == d.id, EscrowDispute.status == "open")
                     .values(status="resolved", resolution=split).execution_options(synchronize_session=False))
    if res.rowcount != 1:
        raise Conflict("this dispute was resolved by someone else")
    db.refresh(d)
    return apply_resolution(db, d.id, split, actor=user_id)


def parse_resolution(resolution: Any) -> dict[str, int] | None:
    """Accept {"buyer_bps","seller_bps"} as a dict or a JSON string; None when it carries no split."""
    if isinstance(resolution, str):
        try:
            resolution = json.loads(resolution)
        except ValueError:
            return None
    if not isinstance(resolution, dict) or "buyer_bps" not in resolution or "seller_bps" not in resolution:
        return None
    return {"buyer_bps": int(resolution["buyer_bps"]), "seller_bps": int(resolution["seller_bps"])}


def note_unsplit_resolution(db: Session, dispute_id: str, payload: dict[str, Any]) -> None:
    """Governance resolved (or gave up on) a dispute without a money split: a moderator must apply one."""
    deal = db.execute(select(EscrowDeal).where(EscrowDeal.dispute_id == dispute_id)).scalar_one_or_none()
    if deal is None or deal.state != "disputed":
        return
    record(db, deal, None, "resolution_needs_split", None, dispute_id=dispute_id,
           outcome=str(payload.get("outcome", ""))[:64], resolved=bool(payload.get("resolved", False)))


def apply_resolution(db: Session, dispute_id: str, resolution: dict[str, Any], actor: str | None = None) -> dict:
    """Split every unsettled milestone per the resolution, once per dispute (the deal row is locked and the
    `resolution:{dispute_id}` event is unique). Card refunds/transfers run after commit with server-only keys."""
    require_payments_open(db)
    deal = payout.lock_deal(db, dispute_id=dispute_id)
    if deal.state != "disputed" or already_done(db, deal.id, f"resolution:{dispute_id}"):
        return {"deal_id": deal.id, "state": deal.state, "outcome": deal.outcome}
    b, s = int(resolution.get("buyer_bps", 0)), int(resolution.get("seller_bps", 0))
    if b < 0 or s < 0 or b + s != money.BPS:
        raise BadRequest("buyer_bps + seller_bps must equal 10000")
    card = payout.is_card(deal)
    for ms in milestones(db, deal.id):
        if ms.state in SETTLED or (ms.payout or {}).get("outcome", "").startswith("dispute"):
            continue
        if card and ms.state in ("releasing", "payout_failed"):
            continue  # an approved payout is in flight (or awaiting a retry): it completes as a release
        parts = money.split(ms.amount_minor, b, s, deal.fee_bps)
        key = f"resolve:{dispute_id}:{ms.id}"
        if card:
            ops = []
            if parts["buyer_refund"]:
                ops.append(payout.op("refund", key + ":r", parts["buyer_refund"], "refund"))
            if parts["seller_net"] or parts["fee"]:
                ops.append(payout.op("release", key + ":t", parts["seller_net"] + parts["fee"], "transfer",
                                     fee=parts["fee"]))
            final = "refunded" if parts["seller_net"] + parts["fee"] == 0 else "split"
            payout.claim(db, deal, ms, (ms.state,), amounts=parts, outcome="dispute", final_state=final, ops=ops,
                         event="milestone_settled", actor=actor, event_data={"dispute_id": dispute_id})
        else:
            outcome = "dispute_buyer_wins" if b >= s else "dispute_seller_wins"
            coord = get_psbt_coordinator()
            from .service import key_mode

            if key_mode(deal) == "legacy_agora" and getattr(coord, "needs_wallet_signatures", False):
                raise Conflict("LEGACY Agora-key deals cannot use the real coordinator (no KMS signer exists)")
            pid = _build(deal, {"buyer": parts["buyer_refund"], "seller": parts["seller_net"],
                                "agora_fee": parts["fee"]})
            if key_mode(deal) == "legacy_agora":  # LEGACY: Agora's KMS key co-signs (off by default)
                coord.add_signature(pid, "agora")
            # arbiter mode: the arbiter co-signs from their own wallet via /cosign; Agora signs nothing
            ms.payout = {**parts, "psbt_id": pid, "outcome": outcome}
            ms.state = "releasing"
        db.flush()
    record(db, deal, actor, "resolution_applied", None, idem_key=f"resolution:{dispute_id}", dispute_id=dispute_id,
           buyer_bps=b, seller_bps=s)
    deal.outcome = "refunded" if s == 0 else "split"
    _maybe_finish(db, deal, actor)
    return {"deal_id": deal.id, "state": deal.state, "outcome": deal.outcome}
