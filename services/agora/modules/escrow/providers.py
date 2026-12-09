"""Payment rails behind small interfaces. Nothing here moves real money; tests use the fakes only.

Card rail: `CardEscrowProvider` (licensed partner holds the funds; Agora never does).
Crypto rail: `ChainWatcher` (funding detection) and `PsbtCoordinator` (PSBT build/collect signatures).
"""
from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from agora.core.ids import new_id

from .stripe_connect import StripeConnectEscrow  # noqa: F401 - re-exported: the real card adapter


# --- card rail -------------------------------------------------------------------------------------
class CardEscrowProvider(Protocol):
    name: str

    def create_hold(self, deal_id: str, amount_minor: int, currency: str, idempotency_key: str,
                    seller_account: str | None = None) -> dict: ...
    def release(self, hold_ref: str, seller_account: str, amount_minor: int, fee_minor: int,
                idempotency_key: str, currency: str = "usd") -> dict: ...
    def refund(self, hold_ref: str, amount_minor: int, idempotency_key: str,
               seller_account: str | None = None) -> dict: ...
    def parse_webhook(self, body: bytes, signature: str) -> dict: ...
    def find_by_key(self, op: str, idempotency_key: str, *, hold_ref: str, seller_account: str | None,
                    since: Any = None) -> dict | None:
        """The payout ("release") / refund created with this server key, in the shape `release`/`refund` return,
        or None if the partner has none. Asked before an interrupted payout is ever sent again."""
        ...


@dataclass
class FakeCardEscrow:
    """In-memory partner. Idempotent per key, like the real APIs.

    `release_status` / `refund_status_default`: what a new payout/refund reports at creation ("paid"/"refunded" by
    default; tests set "pending" to model a partner that confirms later). `set_status(ref, status)` changes what
    a status poll returns. `parse_webhook` fills a funding event's amount, currency, deal and account from the
    hold it created (as the real partner object carries them) unless the body gives its own."""

    name: str = "fake_card"
    secret: str = "test-webhook-secret"
    calls: list[tuple[str, dict]] = field(default_factory=list)
    _done: dict[str, dict] = field(default_factory=dict)
    release_status: str = "paid"
    refund_status_default: str = "refunded"
    statuses: dict[str, str] = field(default_factory=dict)

    def _once(self, op: str, key: str, result: Callable[[], dict]) -> dict:
        if key not in self._done:
            self._done[key] = result()
            self.calls.append((op, self._done[key]))
        return self._done[key]

    def create_hold(self, deal_id, amount_minor, currency, idempotency_key, seller_account=None):
        return self._once("create_hold", idempotency_key, lambda: {
            "ref": new_id("hold"), "deal_id": deal_id, "amount_minor": amount_minor, "currency": currency,
            "seller_account": seller_account,
            "checkout_url": f"https://checkout.example.invalid/{deal_id}", "status": "requires_payment"})

    def release(self, hold_ref, seller_account, amount_minor, fee_minor, idempotency_key, currency="usd"):
        return self._once("release", idempotency_key, lambda: {
            "ref": new_id("tr"), "hold_ref": hold_ref, "to": seller_account, "amount_minor": amount_minor,
            "fee_minor": fee_minor, "currency": currency, "status": self.release_status})

    def refund(self, hold_ref, amount_minor, idempotency_key, seller_account=None):
        return self._once("refund", idempotency_key, lambda: {
            "ref": new_id("re"), "hold_ref": hold_ref, "amount_minor": amount_minor,
            "status": self.refund_status_default})

    def find_by_key(self, op, idempotency_key, *, hold_ref="", seller_account=None, since=None):
        r = self._done.get(idempotency_key)
        return dict(r) if r is not None and any(o == op and c is r for o, c in self.calls) else None

    def _lookup(self, ref):
        return next((r for _, r in self.calls if r.get("ref") == ref), None)

    def set_status(self, ref, status):
        self.statuses[ref] = status

    def payout_status(self, ref, seller_account=None):
        r = self._lookup(ref) or {}
        return {"ref": ref, "status": self.statuses.get(ref, r.get("status")), "amount_minor": r.get("amount_minor"),
                "currency": r.get("currency")}

    def refund_status(self, ref, seller_account=None):
        r = self._lookup(ref) or {}
        return {"ref": ref, "status": self.statuses.get(ref, r.get("status")), "amount_minor": r.get("amount_minor")}

    def onboard_seller(self, user_id, email, country, return_url, refresh_url, idempotency_key, account=None):
        acct = account or "acct_fake_" + hashlib.sha256(user_id.encode()).hexdigest()[:16]
        return {"account": acct, "onboarding_url": f"https://connect.example.invalid/onboard/{acct}"}

    def sign(self, body: bytes) -> str:
        return hmac.new(self.secret.encode(), body, hashlib.sha256).hexdigest()

    def parse_webhook(self, body, signature):
        if not hmac.compare_digest(self.sign(body), signature or ""):
            raise ValueError("bad webhook signature")
        data = json.loads(body)
        hold = (self._lookup(data.get("hold_ref")) or {}) if data.get("type") == "funded" else {}
        return {"type": data["type"], "hold_ref": data.get("hold_ref"),
                "deal_id": data.get("deal_id", hold.get("deal_id")),
                "amount_minor": data.get("amount_minor", hold.get("amount_minor")),
                "currency": data.get("currency", hold.get("currency")),
                "account": data.get("account", hold.get("seller_account")),
                "object_id": data.get("object_id"), "status": data.get("status"), "event_id": data.get("event_id")}


# --- crypto rail -----------------------------------------------------------------------------------
class ChainWatcher(Protocol):
    def funded_amount(self, address: str, min_conf: int = 1) -> int: ...


class PsbtCoordinator(Protocol):
    """Fake: `FakePsbtCoordinator`. Real: `psbt.MultisigPsbtCoordinator` (needs_wallet_signatures=True: every
    signature arrives as a PSBT signed in the signer's own wallet; Agora never signs)."""

    needs_wallet_signatures: bool

    def build(self, descriptor: str, outputs: dict[str, int], **context: Any) -> str: ...
    def add_signature(self, psbt_id: str, signer_role: str, signed_psbt: str | None = None) -> None: ...
    def signers(self, psbt_id: str) -> set[str]: ...
    def finalize(self, psbt_id: str) -> str: ...


@dataclass
class FakeChainWatcher:
    """Tests set `balances[address]`. The real one is `chain.CoreChainWatcher` (Bitcoin Core, watch-only)."""

    balances: dict[str, int] = field(default_factory=dict)

    def funded_amount(self, address, min_conf=1):
        return self.balances.get(address, 0)


@dataclass
class FakePsbtCoordinator:
    """Records which roles signed. The real one is `psbt.MultisigPsbtCoordinator` (BIP-174 PSBTs signed in
    the users' own wallets)."""

    psbts: dict[str, dict] = field(default_factory=dict)
    needs_wallet_signatures: bool = False

    def build(self, descriptor, outputs, **context):
        pid = new_id("psbt")
        self.psbts[pid] = {"descriptor": descriptor, "outputs": dict(outputs), "sigs": set(), "context": context}
        return pid

    def psbt(self, psbt_id):
        return ""

    def add_signature(self, psbt_id, signer_role, signed_psbt=None):
        self.psbts[psbt_id]["sigs"].add(signer_role)

    def signers(self, psbt_id):
        return set(self.psbts[psbt_id]["sigs"])

    def finalize(self, psbt_id):
        if not (can_spend(self.signers(psbt_id)) or can_spend(self.signers(psbt_id), "arbiter")):
            raise PermissionError("2 of 3 signatures required")
        return "txid_" + hashlib.sha256(psbt_id.encode()).hexdigest()


# --- policy ------------------------------------------------------------------------------------
# Default key mode ("arbiter"): the three keys are buyer, seller and the NAMED ARBITER; Agora holds no key.
# LEGACY mode ("legacy_agora", off by default, see compliance.EscrowConfig.legacy_agora_key): Agora's KMS key is
# the third key. Kept only for wave-1 deals/tests; the locked design (docs/spec/locked-ideas.md) holds no key.
ROLES = ("buyer", "seller", "agora")
ARBITER_ROLES = ("buyer", "seller", "arbiter")


def can_spend(signers: set[str], mode: str = "legacy_agora") -> bool:
    """2-of-3 policy: any two distinct roles of the deal's key set. A single party can never spend.

    In arbiter mode an "agora" signature counts for nothing (Agora has no key)."""
    roles = ARBITER_ROLES if mode == "arbiter" else ROLES
    return len(set(signers) & set(roles)) >= 2


def required_cosigners(outcome: str, mode: str = "legacy_agora") -> set[str]:
    """Who signs for each outcome. The third key only co-signs with the side the outcome favours."""
    third = "arbiter" if mode == "arbiter" else "agora"
    table = {
        "release": {"buyer", "seller"},
        "dispute_seller_wins": {third, "seller"},
        "dispute_buyer_wins": {third, "buyer"},
        "mutual_refund": {"buyer", "seller"},
        # release rules (arbiter mode): a passed automatic check or a time-out is countersigned by the arbiter
        "check_release": {third, "seller"},
        "timeout_release": {third, "seller"},
        "timeout_refund": {third, "buyer"},
    }
    return table[outcome]


def build_spend(deal: Any, outputs: dict[str, int]) -> str:
    """Build a crypto spend for `deal` with everything a real coordinator needs: the three role keys, the
    escrow script and address, and payout addresses (buyer/seller from `deal.meta["payout_addresses"]`, the
    platform fee address from `EscrowConfig.btc_fee_address`)."""
    from .compliance import get_config
    from .service import key_mode, third_pubkey

    third = "arbiter" if key_mode(deal) == "arbiter" else "agora"
    payout = dict((deal.meta or {}).get("payout_addresses") or {})
    ctx = {"keys": {"buyer": deal.buyer_pubkey, "seller": deal.seller_pubkey, third: third_pubkey(deal)},
           "witness_script": deal.witness_script, "address": deal.address,
           "addresses": {**payout, "agora_fee": get_config().btc_fee_address}}
    return get_psbt_coordinator().build(deal.descriptor or "", outputs, **ctx)


def bitcoin_core_providers(rpc_url: str, rpc_user: str, rpc_password: str, network: str = "regtest",
                           fee_rate_sat_vb: float = 2.0, min_conf: int = 1,
                           wallet: str = "agora-watch") -> tuple[ChainWatcher, PsbtCoordinator]:
    """Real watcher + coordinator on a Bitcoin Core node. Call `set_providers(watcher=..., psbt=...)` with them.
    Only regtest has been run; see README for what mainnet still needs."""
    from .chain import BitcoinRpc, CoreChainWatcher
    from .psbt import MultisigPsbtCoordinator

    watcher = CoreChainWatcher(BitcoinRpc(rpc_url, rpc_user, rpc_password), wallet=wallet)
    return watcher, MultisigPsbtCoordinator(watcher, network, fee_rate_sat_vb, min_conf)


# --- registry: chosen by settings on first use, overridable in tests -----------------------------------
_card: CardEscrowProvider | None = None
_watcher: ChainWatcher | None = None
_psbt: PsbtCoordinator | None = None


def card_provider_from_settings() -> CardEscrowProvider:
    """AGORA_ESCROW_CARD_PROVIDER: fake (default) | stripe (Stripe Connect with AGORA_ESCROW_STRIPE_SECRET_KEY)."""
    from agora.core.config import get_settings

    s = get_settings()
    name = s.escrow_card_provider.strip().lower()
    if name == "fake":
        return FakeCardEscrow()
    if name == "stripe":
        if not s.escrow_stripe_secret_key:
            raise LookupError("AGORA_ESCROW_CARD_PROVIDER=stripe needs AGORA_ESCROW_STRIPE_SECRET_KEY")
        from .stripe_connect import StripeConnectEscrow, httpx_transport

        return StripeConnectEscrow(httpx_transport(s.escrow_stripe_secret_key), s.escrow_stripe_webhook_secret,
                                   api_base=s.escrow_stripe_api_base)
    raise LookupError(f"unknown AGORA_ESCROW_CARD_PROVIDER {name!r} (fake | stripe)")


def chain_providers_from_settings() -> tuple[ChainWatcher, PsbtCoordinator]:
    """AGORA_ESCROW_CHAIN_PROVIDER: fake (default) | bitcoin_core (watcher + 2-of-3 PSBT coordinator on a node)."""
    from agora.core.config import get_settings

    s = get_settings()
    name = s.escrow_chain_provider.strip().lower()
    if name == "fake":
        return FakeChainWatcher(), FakePsbtCoordinator()
    if name == "bitcoin_core":
        if not (s.escrow_btc_rpc_url and s.escrow_btc_rpc_user and s.escrow_btc_rpc_password):
            raise LookupError("AGORA_ESCROW_CHAIN_PROVIDER=bitcoin_core needs AGORA_ESCROW_BTC_RPC_URL/_USER/_PASSWORD")
        if s.escrow_btc_fee_address:
            from .compliance import get_config

            if get_config().btc_fee_address is None:
                get_config().btc_fee_address = s.escrow_btc_fee_address
        return bitcoin_core_providers(s.escrow_btc_rpc_url, s.escrow_btc_rpc_user, s.escrow_btc_rpc_password,
                                      s.escrow_btc_network, s.escrow_btc_fee_rate_sat_vb, s.escrow_btc_min_conf,
                                      s.escrow_btc_wallet)
    raise LookupError(f"unknown AGORA_ESCROW_CHAIN_PROVIDER {name!r} (fake | bitcoin_core)")


def get_card_provider() -> CardEscrowProvider:
    global _card
    if _card is None:
        _card = card_provider_from_settings()
    return _card


def _chain() -> None:
    global _watcher, _psbt
    if _watcher is None or _psbt is None:
        watcher, psbt = chain_providers_from_settings()
        _watcher, _psbt = _watcher or watcher, _psbt or psbt


def get_chain_watcher() -> ChainWatcher:
    _chain()
    return _watcher  # type: ignore[return-value]


def get_psbt_coordinator() -> PsbtCoordinator:
    _chain()
    return _psbt  # type: ignore[return-value]


def set_providers(card: CardEscrowProvider | None = None, watcher: ChainWatcher | None = None,
                  psbt: PsbtCoordinator | None = None) -> None:
    """Tests: force providers. Arguments left out become fakes."""
    global _card, _watcher, _psbt
    _card = card or FakeCardEscrow()
    _watcher = watcher or FakeChainWatcher()
    _psbt = psbt or FakePsbtCoordinator()


def reset_providers() -> None:
    """Forget the chosen providers; the next use selects them from settings again."""
    global _card, _watcher, _psbt
    _card = _watcher = _psbt = None
