"""Second crypto option: an EXISTING, AUDITED open-source escrow smart contract holding a dollar-pegged coin (USDC).

Agora writes and deploys NO contract code. This file is only the interface Agora would use to talk to such a
contract, plus an in-memory fake that models the rules the chosen contract must enforce:
- funds go only to the buyer, the seller, or split between them (plus the platform fee to a fee address set at
  creation, if the contract supports it); the arbiter can rule but never receive or redirect funds;
- Agora holds no key and has no admin power over the contract.
Which contract, which chain, and the review of its audit are HUMAN / LEGAL decisions (docs/NEEDS_HUMAN.md).
The coin's issuer can freeze addresses and a contract bug could lose funds: users must be told. Not wired into the
deal flow yet; behind the AGORA_FLAG_ESCROW_STABLECOIN flag (off).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Protocol

from agora.core.ids import new_id

OUTCOMES = ("pay_seller", "refund_buyer", "split")


def enabled() -> bool:
    return os.environ.get("AGORA_FLAG_ESCROW_STABLECOIN", "0") == "1"


class StablecoinEscrow(Protocol):
    def open_escrow(self, deal_id: str, buyer_address: str, seller_address: str, arbiter_address: str,
                    amount_minor: int, token: str = "USDC") -> str: ...
    def funded_amount(self, ref: str) -> int: ...
    def release(self, ref: str, signer_address: str) -> dict: ...
    def refund(self, ref: str, signer_address: str) -> dict: ...
    def arbiter_rule(self, ref: str, signer_address: str, outcome: str, buyer_bps: int = 0) -> dict: ...


@dataclass
class FakeStablecoinEscrow:
    """Models the contract rules: buyer releases to seller, seller refunds buyer, arbiter picks one of 3 outcomes."""

    escrows: dict[str, dict] = field(default_factory=dict)

    def open_escrow(self, deal_id, buyer_address, seller_address, arbiter_address, amount_minor, token="USDC"):
        if len({buyer_address, seller_address, arbiter_address}) != 3:
            raise ValueError("buyer, seller and arbiter must be distinct addresses")
        ref = new_id("usdc")
        self.escrows[ref] = {"deal_id": deal_id, "buyer": buyer_address, "seller": seller_address,
                             "arbiter": arbiter_address, "amount": int(amount_minor), "token": token,
                             "funded": 0, "settled": None}
        return ref

    def deposit(self, ref: str, amount_minor: int) -> None:  # test helper: the buyer's wallet pays in
        self.escrows[ref]["funded"] += int(amount_minor)

    def funded_amount(self, ref):
        return self.escrows[ref]["funded"]

    def _pay(self, ref: str, buyer_part: int) -> dict:
        e = self.escrows[ref]
        if e["settled"]:
            return e["settled"]
        total = e["funded"]
        e["settled"] = {e["buyer"]: buyer_part, e["seller"]: total - buyer_part}
        return e["settled"]

    def release(self, ref, signer_address):
        if signer_address != self.escrows[ref]["buyer"]:
            raise PermissionError("only the buyer can release to the seller")
        return self._pay(ref, 0)

    def refund(self, ref, signer_address):
        if signer_address != self.escrows[ref]["seller"]:
            raise PermissionError("only the seller can refund the buyer voluntarily")
        return self._pay(ref, self.escrows[ref]["funded"])

    def arbiter_rule(self, ref, signer_address, outcome, buyer_bps=0):
        e = self.escrows[ref]
        if signer_address != e["arbiter"]:
            raise PermissionError("only the named arbiter can rule")
        if outcome not in OUTCOMES:
            raise ValueError("the contract allows only pay_seller, refund_buyer or split")
        if outcome == "pay_seller":
            return self._pay(ref, 0)
        if outcome == "refund_buyer":
            return self._pay(ref, e["funded"])
        if not 0 <= int(buyer_bps) <= 10_000:
            raise ValueError("buyer_bps must be within 0..10000")
        return self._pay(ref, e["funded"] * int(buyer_bps) // 10_000)
