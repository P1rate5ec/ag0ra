"""Exact integer money maths. Amounts are integer minor units (cents, satoshis); never floats."""
from __future__ import annotations

BPS = 10_000


def fee_minor(amount_minor: int, fee_bps: int) -> int:
    """Platform fee, rounded half up to the nearest minor unit; never more than the amount."""
    if amount_minor < 0 or not 0 <= fee_bps <= BPS:
        raise ValueError("amount must be >= 0 and fee_bps in [0, 10000]")
    return (amount_minor * fee_bps + BPS // 2) // BPS


def release_breakdown(amount_minor: int, fee_bps: int) -> dict[str, int]:
    """What a milestone release pays out: seller net + platform fee == amount, exactly."""
    fee = fee_minor(amount_minor, fee_bps)
    return {"gross": amount_minor, "fee": fee, "seller_net": amount_minor - fee}


def split(amount_minor: int, buyer_bps: int, seller_bps: int, fee_bps: int) -> dict[str, int]:
    """Dispute resolution split. Fee is charged only on the seller's share; parts always sum to the amount.

    The buyer's share is rounded down; any remainder unit goes to the seller side so nothing is lost.
    """
    if buyer_bps < 0 or seller_bps < 0 or buyer_bps + seller_bps != BPS:
        raise ValueError("buyer_bps + seller_bps must equal 10000")
    buyer = amount_minor * buyer_bps // BPS
    seller_gross = amount_minor - buyer
    fee = fee_minor(seller_gross, fee_bps)
    return {"gross": amount_minor, "buyer_refund": buyer, "seller_net": seller_gross - fee, "fee": fee}
