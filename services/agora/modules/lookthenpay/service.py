"""Look, Then Pay orchestration: listing -> purchase -> sealed deposit (+ escrow deal) -> funding -> check ->
atomic exchange (key release + payment together) or refund + wipe.

Atomicity: the key release (a seal approval, a DB write) and the payment release (escrow) run inside one
SAVEPOINT, key first, payment last. If the payment step fails, the savepoint rolls back and the key is NOT
released; if the key step fails, payment is never attempted. Either way the purchase is `exchange_failed` and can
be retried (escrow/processor calls are idempotent per milestone, so a retry never pays twice) or abandoned
(refund + wipe). Card rail only ("payment on acceptance") in this first version.
"""
from __future__ import annotations

import base64
import binascii
import inspect
import logging
import re
from typing import Any

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound

from .checker import ASSERTION_KINDS, get_checker, get_ground
from .models import LtpListing, LtpPurchase

log = logging.getLogger("agora.lookthenpay")
HEX64 = re.compile(r"^[0-9a-f]{64}$")


def _escrow():
    from agora.modules.escrow import api as escrow

    return escrow


def _seal():
    from agora.modules.seal import api as seal

    return seal


# --- listings --------------------------------------------------------------------------------------
def create_listing(db: Session, seller_id: str, title: str, descriptor: dict, assertions: list[dict],
                   artifact_sha256: str, price_minor: int, currency: str = "USD") -> LtpListing:
    if not HEX64.match(artifact_sha256 or ""):
        raise BadRequest("artifact_sha256 must be a SHA-256 hex digest")
    if price_minor <= 0:
        raise BadRequest("price must be positive (minor units)")
    if not assertions:
        raise BadRequest("at least one machine-checkable assertion is required")
    seen: set[str] = set()
    clean = []
    for i, a in enumerate(assertions):
        aid = str(a.get("id") or f"a{i + 1}")
        if a.get("kind") not in ASSERTION_KINDS or aid in seen:
            raise BadRequest(f"assertion kind must be one of {ASSERTION_KINDS} with unique ids")
        seen.add(aid)
        clean.append({"id": aid, "kind": a["kind"], "params": dict(a.get("params") or {})})
    row = LtpListing(seller_id=seller_id, title=title[:200], descriptor=dict(descriptor or {}), assertions=clean,
                     artifact_sha256=artifact_sha256, price_minor=int(price_minor), currency=currency.upper())
    db.add(row)
    db.flush()
    events.publish(db, "lookthenpay.listed", {"listing_id": row.id, "seller_id": seller_id})
    return row


def get_listing(db: Session, listing_id: str) -> LtpListing:
    row = db.get(LtpListing, listing_id)
    if row is None or row.state != "listed":
        raise NotFound("listing not found")
    return row


def withdraw(db: Session, listing_id: str, user_id: str) -> LtpListing:
    row = get_listing(db, listing_id)
    if row.seller_id != user_id:
        raise NotFound("listing not found")
    row.state = "withdrawn"
    return row


# --- purchases -------------------------------------------------------------------------------------
def get_purchase(db: Session, purchase_id: str, user_id: str | None = None) -> LtpPurchase:
    p = db.get(LtpPurchase, purchase_id)
    if p is None or (user_id is not None and user_id not in (p.buyer_id, p.seller_id)):
        raise NotFound("purchase not found")
    return p


def start_purchase(db: Session, listing_id: str, buyer_id: str) -> LtpPurchase:
    listing = get_listing(db, listing_id)
    if buyer_id == listing.seller_id:
        raise BadRequest("you cannot buy your own listing")
    try:
        from agora.modules.moderation import api as moderation

        if moderation.is_blocked(db, buyer_id, listing.seller_id):
            raise Forbidden("you cannot buy from this seller")
    except ImportError:
        pass
    p = LtpPurchase(listing_id=listing.id, buyer_id=buyer_id, seller_id=listing.seller_id)
    db.add(p)
    db.flush()
    _emit(db, p, "requested")
    return p


def deposit(db: Session, purchase_id: str, seller_id: str, key_b64: str, ciphertext_location: str = "",
            arbiter_id: str | None = None) -> LtpPurchase:
    """Seller seals the decryption key and places the encrypted artifact on the sealed ground; the escrow
    deal is created with the key seal as its acceptance check, and the seller signs it."""
    p = get_purchase(db, purchase_id, seller_id)
    if p.seller_id != seller_id:
        raise Forbidden("only the seller deposits")
    if p.state != "awaiting_deposit":
        return p
    try:
        key = base64.b64decode(key_b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise BadRequest("key must be base64") from exc
    if not 16 <= len(key) <= 4096:
        raise BadRequest("key must be 16..4096 bytes")
    listing = db.get(LtpListing, p.listing_id)
    seal = _seal().seal_payload(db, seller_id, key, "lookthenpay_key", {"purchase_id": p.id},
                                store_ciphertext=True, release_policy={"type": "all_of", "approvers": [seller_id]})
    ground = get_ground()
    p.ground_session_id = ground.open(listing.id, seller_id, p.buyer_id)
    ground.load(p.ground_session_id, listing.artifact_sha256, {})
    p.key_seal_id, p.ciphertext_location = seal["seal_id"], ciphertext_location[:1000]
    escrow = _escrow()
    card = {"deliverable": f"{listing.title} (sha256 {listing.artifact_sha256})",
            "check": {"kind": "look_then_pay", "assertions": listing.assertions},
            "licence": {"terms": str((listing.descriptor or {}).get("licence", "")),
                        "ipregistry_record_ids": list((listing.descriptor or {}).get("ipregistry_record_ids", []))}}
    deal = escrow.create_deal(db, p.buyer_id, seller_id, f"Look, Then Pay: {listing.title}",
                              [{"amount_minor": listing.price_minor, "description": "key on passed check",
                                "condition": "seal_unsealed", "params": {"seal_id": p.key_seal_id}}],
                              buyer_id=p.buyer_id, purpose="dataset", currency=listing.currency, card=card,
                              arbiter_id=arbiter_id)
    p.deal_id, p.milestone_id = deal["id"], deal["milestones"][0]["id"]
    escrow.propose(db, p.deal_id, p.buyer_id)
    escrow.sign(db, p.deal_id, seller_id)
    p.state = "deposited"
    _emit(db, p, "deposited")
    return p


def place_artifact(db: Session, purchase_id: str, seller_id: str, data: bytes) -> dict:
    """Seller places the artifact bytes on the sealed ground (must hash to the listing's sha256)."""
    p = get_purchase(db, purchase_id, seller_id)
    if p.seller_id != seller_id:
        raise Forbidden("only the seller places the artifact")
    if p.state != "deposited":
        raise Conflict(f"purchase is {p.state}")
    ground = get_ground()
    if not hasattr(ground, "stage_artifact"):
        raise Conflict("this ground takes no artifact upload")
    try:
        info = ground.stage_artifact(p.ground_session_id, data)
    except Exception as exc:
        raise BadRequest(str(exc)) from exc
    return {"purchase_id": p.id, **info}


def fund(db: Session, purchase_id: str, buyer_id: str) -> dict:
    """Buyer signs the deal and starts card checkout (payment on acceptance). Funded on the processor webhook."""
    p = get_purchase(db, purchase_id, buyer_id)
    if p.buyer_id != buyer_id:
        raise Forbidden("only the buyer funds")
    if p.state != "deposited":
        raise Conflict(f"purchase is {p.state}")
    escrow = _escrow()
    escrow.sign(db, p.deal_id, buyer_id)
    return escrow.fund(db, p.deal_id, buyer_id, idem_key=f"ltp:{p.id}")


def _deal_state(db: Session, p: LtpPurchase) -> str:
    return _escrow().deal_status(db, p.deal_id)["state"]


def _takes_db(fn: Any) -> bool:
    try:
        return "db" in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False


def run_check(db: Session, purchase_id: str, user_id: str | None) -> LtpPurchase:
    """Evaluate the assertions on the sealed copy, then exchange (pass) or refund + wipe (fail)."""
    p = get_purchase(db, purchase_id, user_id)
    if p.state in ("exchanged", "refunded"):
        return p
    if p.state == "exchange_failed":
        return _exchange(db, p)
    if p.state != "deposited" or _deal_state(db, p) not in ("funded", "in_progress"):
        raise Conflict("the buyer's money must be locked before the check runs")
    listing = db.get(LtpListing, p.listing_id)
    ground = get_ground()
    if hasattr(ground, "check"):  # the whole evaluation runs sealed; only pass/fail comes out
        try:
            # the sealed ground takes `db`: its "execution" kill-switch check then reuses this transaction
            extra = {"db": db} if _takes_db(ground.check) else {}
            raw = ground.check(p.ground_session_id, listing.assertions, **extra)
        except HTTPException:  # operator kill switch (503)
            raise
        except Exception as exc:
            raise Conflict(f"sealed check could not run: {exc}") from exc
    else:
        raw = get_checker().evaluate(listing.assertions, ground.facts(p.ground_session_id))
    p.results = {a["id"]: bool(raw.get(a["id"], False)) for a in listing.assertions}  # pass/fail only
    escrow = _escrow()
    ms = next(m for m in escrow.deal_status(db, p.deal_id)["milestones"] if m["id"] == p.milestone_id)
    if ms["state"] == "pending":
        escrow.deliver(db, p.deal_id, p.milestone_id, p.seller_id, [listing.artifact_sha256], p.key_seal_id,
                       "sealed on neutral ground")
    if all(p.results.values()):
        return _exchange(db, p)
    return _fail(db, p, "check failed")


def _exchange(db: Session, p: LtpPurchase) -> LtpPurchase:
    seal, escrow = _seal(), _escrow()
    sp = db.begin_nested()
    try:
        seal.approve_release(db, p.key_seal_id, p.seller_id)  # 1. key (DB only: rolled back on failure)
        if not seal.is_released(db, p.key_seal_id):
            raise RuntimeError("key seal did not release")
        escrow.release_on_check(db, p.deal_id, p.milestone_id, None)  # 2. money (idempotent per milestone)
        st = escrow.deal_status(db, p.deal_id)
        ms = next(m for m in st["milestones"] if m["id"] == p.milestone_id)
        if ms["state"] not in ("released", "releasing"):  # releasing = provider payout queued after commit
            raise RuntimeError(f"payment not released ({ms['state']})")
        sp.commit()
    except Exception as exc:  # noqa: BLE001 - compensate: neither side moves
        sp.rollback()
        log.warning("lookthenpay exchange failed for %s: %s", p.id, type(exc).__name__)
        p.state, p.error = "exchange_failed", f"{type(exc).__name__}: {str(exc)[:200]}"
        db.flush()
        _emit(db, p, "exchange_failed")
        return p
    p.state, p.error = "exchanged", None
    db.flush()
    _emit(db, p, "exchanged")
    return p


def _fail(db: Session, p: LtpPurchase, reason: str) -> LtpPurchase:
    escrow = _escrow()
    escrow.refund_milestone(db, p.deal_id, p.milestone_id, reason="ltp_check_failed")
    try:
        get_ground().wipe(p.ground_session_id)
        wiped = True
    except Exception:
        log.exception("ground wipe failed")
        wiped = False
    p.state, p.error = "refunded", None if wiped else "wipe pending"
    db.flush()
    _emit(db, p, "refunded", reason=reason)
    return p


def abandon(db: Session, purchase_id: str, user_id: str) -> LtpPurchase:
    """After a failed exchange either side may stop: buyer refunded, ground wiped, key stays sealed."""
    p = get_purchase(db, purchase_id, user_id)
    if p.state != "exchange_failed":
        raise Conflict("only a failed exchange can be abandoned")
    return _fail(db, p, "abandoned after failed exchange")


def key_for_buyer(db: Session, purchase_id: str, buyer_id: str) -> bytes:
    p = get_purchase(db, purchase_id, buyer_id)
    if p.buyer_id != buyer_id or p.state != "exchanged":
        raise NotFound("no key available")
    key = _seal().release_payload(db, p.key_seal_id)
    if key is None:
        raise Conflict("key not released")
    return key


def _emit(db: Session, p: LtpPurchase, fact: str, **extra: Any) -> None:
    events.publish(db, f"lookthenpay.{fact}", {"purchase_id": p.id, "listing_id": p.listing_id,
                                               "buyer_id": p.buyer_id, "seller_id": p.seller_id,
                                               "deal_id": p.deal_id, **extra})


def to_dict(p: LtpPurchase) -> dict:
    return {"id": p.id, "listing_id": p.listing_id, "buyer_id": p.buyer_id, "seller_id": p.seller_id,
            "state": p.state, "deal_id": p.deal_id, "key_seal_id": p.key_seal_id,
            "ground_session_id": p.ground_session_id, "results": p.results, "error": p.error}


def listing_dict(row: LtpListing) -> dict:
    return {"id": row.id, "seller_id": row.seller_id, "title": row.title, "descriptor": row.descriptor,
            "assertions": row.assertions, "artifact_sha256": row.artifact_sha256, "price_minor": row.price_minor,
            "currency": row.currency, "state": row.state}


def delete_user_data(db: Session, user_id: str) -> None:
    for row in db.execute(select(LtpListing).where(LtpListing.seller_id == user_id)).scalars():
        row.state, row.descriptor, row.title = "withdrawn", {}, "[deleted]"
    for p in db.execute(select(LtpPurchase).where(or_(LtpPurchase.buyer_id == user_id,
                                                      LtpPurchase.seller_id == user_id))).scalars():
        p.ciphertext_location = None
    db.flush()
