"""Configurable limits and compliance hooks. Placeholders until a payments lawyer and partner define them."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agora.core.errors import BadRequest, Forbidden

if TYPE_CHECKING:
    from .models import EscrowDeal

OPEN_STATES = ("proposed", "accepted", "funded", "in_progress", "disputed")


@dataclass
class EscrowConfig:
    fee_bps: int = 300  # 3% platform fee on released amounts
    max_deal_minor: int = 1_000_000  # 10,000.00 in the deal currency
    max_open_per_user_minor: int = 2_500_000
    kyc_threshold_minor: int = 300_000  # partner identity checks above this
    web_only_checkout: bool = True  # app-store rules: checkout happens on the web
    currencies: tuple[str, ...] = ("USD", "EUR", "GBP", "BTC")
    networks: tuple[str, ...] = ("mainnet", "testnet", "regtest")
    default_network: str = "regtest"
    # Agora's escrow key: a KMS/HSM reference plus the PUBLIC key it controls. Placeholder values.
    agora_key_ref: str = "kms://agora/escrow/placeholder"
    agora_pubkey: str = "02f9308a019258c31049344f85f89d5229b531c845836f99b08601f113bce036f9"
    sanctioned_user_ids: set[str] = field(default_factory=set)
    # LEGACY, OFF: Agora's key as the third multisig key (wave-1 design). The locked design uses the named
    # arbiter's key and Agora holds none. Only wave-1 tests turn this on.
    legacy_agora_key: bool = False
    default_review_window_hours: int = 72  # buyer silent this long after delivery -> release to seller
    default_grace_hours: int = 48
    # Platform fee output of crypto spends (an address of Agora's own revenue wallet; never a deal key).
    # Required by the real PSBT coordinator when a spend has a fee; None in dev/tests.
    btc_fee_address: str | None = None  # seller misses deadline + grace -> refund to buyer


_config = EscrowConfig()


def get_config() -> EscrowConfig:
    return _config


def set_config(cfg: EscrowConfig | None = None) -> None:
    global _config
    _config = cfg or EscrowConfig()


def kyc_required(deal: EscrowDeal) -> bool:
    """Hook: larger deals need identity checks, done by the partner (Agora does not collect ID documents)."""
    return deal.total_minor >= _config.kyc_threshold_minor


def sanctions_clear(user_id: str | None) -> bool:
    """Placeholder for partner/OFAC screening. Real screening is the partner's job; see NEEDS_HUMAN."""
    return user_id not in _config.sanctioned_user_ids


def check_limits(db: Session, deal: EscrowDeal) -> None:
    from .models import EscrowDeal

    cfg = _config
    if deal.total_minor > cfg.max_deal_minor:
        raise BadRequest(f"deal exceeds the per-deal cap of {cfg.max_deal_minor} minor units")
    for uid in {deal.buyer_id, deal.seller_id} - {None}:
        if not sanctions_clear(uid):
            raise Forbidden("this deal cannot proceed (compliance screening)")
        open_total = db.execute(
            select(func.coalesce(func.sum(EscrowDeal.total_minor), 0)).where(
                (EscrowDeal.buyer_id == uid) | (EscrowDeal.seller_id == uid),
                EscrowDeal.state.in_(OPEN_STATES), EscrowDeal.id != deal.id)
        ).scalar_one()
        if int(open_total) + deal.total_minor > cfg.max_open_per_user_minor:
            raise BadRequest("this deal would exceed a participant's open escrow cap")


def check_checkout_client(client: str | None) -> None:
    if _config.web_only_checkout and (client or "web").lower() in ("ios", "android", "mobile"):
        raise Forbidden("escrow checkout is web-only; open this deal on the website to pay")
