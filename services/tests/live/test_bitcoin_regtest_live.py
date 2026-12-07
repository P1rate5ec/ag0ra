"""Non-custodial 2-of-3 escrow on a REAL Bitcoin Core node in regtest (worthless local coins).

Skipped unless AGORA_LIVE_BTC_RPC_URL is set (scripts/live_money.sh sets it). No fakes on the money path:
Bitcoin Core mines, funds, validates and relays; `CoreChainWatcher` detects deposits and spends with
confirmations; `MultisigPsbtCoordinator` builds PSBTs, checks the signatures and broadcasts. The signers are
"user wallets" played by the test: the buyer signs in a Bitcoin Core wallet holding only the buyer's key
(an independent PSBT implementation), seller and arbiter sign with embit. Agora holds no key at any point.
"""
from __future__ import annotations

import os
import secrets
from decimal import Decimal

import pytest

pytest.importorskip("embit")

from embit import ec, networks
from embit.psbt import PSBT

from agora.core.errors import BadRequest
from agora.modules.escrow import api, bitcoin, compliance, providers, service, settlement
from agora.modules.escrow.chain import BitcoinRpc, CoreChainWatcher, btc_to_sats
from agora.modules.escrow.psbt import MultisigPsbtCoordinator, SpendError
from tests.conftest import auth

URL = os.environ.get("AGORA_LIVE_BTC_RPC_URL", "")
USER = os.environ.get("AGORA_LIVE_BTC_RPC_USER", "agora")
PASSWORD = os.environ.get("AGORA_LIVE_BTC_RPC_PASSWORD", "")
pytestmark = pytest.mark.skipif(not URL, reason="needs a regtest bitcoind (scripts/live_money.sh)")
NET = networks.NETWORKS["regtest"]


@pytest.fixture(scope="module")
def rpc() -> BitcoinRpc:
    r = BitcoinRpc(URL, USER, PASSWORD)
    assert r.call("getblockchaininfo")["chain"] == "regtest"  # never anything else
    if "miner" not in r.call("listwallets"):
        try:
            r.call("loadwallet", "miner")
        except Exception:  # noqa: BLE001
            r.call("createwallet", "miner")
    if r.call("getbalance", wallet="miner") < 1:
        r.call("generatetoaddress", 101, r.call("getnewaddress", wallet="miner"))
    return r


def mine(rpc: BitcoinRpc, n: int = 1) -> None:
    rpc.call("generatetoaddress", n, rpc.call("getnewaddress", wallet="miner"))


class Party:
    """A user's own wallet key (lives only in the test, as it would live only on the user's device)."""

    def __init__(self, rpc: BitcoinRpc, role: str) -> None:
        self.key = ec.PrivateKey(secrets.token_bytes(32))
        self.pub = self.key.get_public_key().sec().hex()
        self.address = rpc.call("getnewaddress", f"{role}-payout", "bech32", wallet="miner")
        self.role = role

    def sign_embit(self, psbt_b64: str) -> str:
        p = PSBT.from_string(psbt_b64)
        assert p.sign_with(self.key) >= 1
        return p.to_string()

    def sign_in_core(self, rpc: BitcoinRpc, psbt_b64: str, others: list[str]) -> str:
        """Sign in a separate Bitcoin Core wallet that holds this party's private key and nothing else."""
        name = f"{self.role}-{secrets.token_hex(4)}"
        rpc.call("createwallet", name, False, True)
        desc = f"wsh(sortedmulti(2,{self.key.wif(NET)},{','.join(others)}))"
        desc += "#" + rpc.call("getdescriptorinfo", desc)["checksum"]
        assert rpc.call("importdescriptors", [{"desc": desc, "timestamp": "now"}], wallet=name)[0]["success"]
        res = rpc.call("walletprocesspsbt", psbt_b64, True, "ALL", True, False, wallet=name)
        rpc.call("unloadwallet", name)
        return res["psbt"]


def received(rpc: BitcoinRpc, address: str) -> int:
    return btc_to_sats(rpc.call("getreceivedbyaddress", address, 0, wallet="miner"))


def fund(rpc: BitcoinRpc, address: str, sats: int) -> str:
    return rpc.call("sendtoaddress", address, str(Decimal(sats) / 100_000_000), wallet="miner")


def test_watcher_and_psbt_release_on_regtest(rpc):
    watcher = CoreChainWatcher(rpc, wallet=f"agora-watch-{secrets.token_hex(3)}")
    coord = MultisigPsbtCoordinator(watcher, "regtest", fee_rate_sat_vb=2, min_conf=1)
    buyer, seller, arb, fee = (Party(rpc, r) for r in ("buyer", "seller", "arbiter", "fee"))
    out = bitcoin.escrow_output([buyer.pub, seller.pub, arb.pub], "regtest")
    addr = out["address"]
    assert rpc.call("getdescriptorinfo", out["descriptor"])["isrange"] is False  # Core parses our descriptor
    assert rpc.call("deriveaddresses", out["descriptor"])[0] == addr  # and derives the same address

    assert watcher.funded_amount(addr, 0) == 0
    fund_txid = fund(rpc, addr, 100_000)
    assert watcher.funded_amount(addr, 0) == 100_000  # seen in the mempool
    assert watcher.funded_amount(addr, 1) == 0
    mine(rpc)
    assert watcher.funded_amount(addr, 1) == 100_000
    assert watcher.funded_amount(addr, 3) == 0  # policy: wait for 3 confirmations
    mine(rpc, 2)
    assert watcher.funded_amount(addr, 3) == 100_000 and watcher.confirmations(fund_txid) == 3

    ctx = {"keys": {"buyer": buyer.pub, "seller": seller.pub, "arbiter": arb.pub},
           "witness_script": out["witness_script"], "address": addr,
           "addresses": {"seller": seller.address, "buyer": buyer.address, "agora_fee": fee.address}}
    pid = coord.build(out["descriptor"], {"seller": 97_000, "agora_fee": 3_000}, **ctx)
    unsigned = coord.psbt(pid)
    decoded = rpc.call("decodepsbt", unsigned)  # Core reads Agora's PSBT
    assert len(decoded["inputs"]) == 1 and decoded["inputs"][0]["witness_script"]["hex"] == out["witness_script"]
    assert coord.summary(pid)["outputs"]["agora_fee"] == 3_000

    with pytest.raises(SpendError):  # no signature at all
        coord.add_signature(pid, "buyer", unsigned)
    with pytest.raises(SpendError):  # someone else's signature does not count for the buyer
        coord.add_signature(pid, "buyer", seller.sign_embit(unsigned))
    tampered = PSBT.from_string(unsigned)
    tampered.outputs[0].value -= 1_000  # (PSBT.tx is rebuilt from the scopes)
    with pytest.raises(SpendError):  # a different transaction is refused
        coord.add_signature(pid, "seller", seller.sign_embit(tampered.to_string()))

    coord.add_signature(pid, "buyer", buyer.sign_in_core(rpc, unsigned, [seller.pub, arb.pub]))
    with pytest.raises(PermissionError):
        coord.finalize(pid)  # one signature is not enough
    coord.add_signature(pid, "seller", seller.sign_embit(unsigned))
    txid = coord.finalize(pid)
    assert coord.finalize(pid) == txid  # idempotent
    assert watcher.is_spent(fund_txid, 0) and watcher.funded_amount(addr, 0) == 0
    assert watcher.confirmations(txid) == 0
    mine(rpc)
    assert coord.confirmations(pid) == 1
    assert received(rpc, fee.address) == 3_000
    assert received(rpc, seller.address) == 97_000 - coord.summary(pid)["miner_fee"]


def _crypto_deal(db, make_user, rpc, amounts=(60_000, 40_000)):
    users = {r: make_user() for r in ("buyer", "seller", "arbiter")}
    parties = {r: Party(rpc, r) for r in ("buyer", "seller", "arbiter")}
    ms = [{"amount_minor": a} for a in amounts]
    did = api.create_deal(db, users["buyer"].id, users["seller"].id, "regtest deal", ms, rail="crypto",
                          currency="BTC", arbiter_id=users["arbiter"].id)["id"]
    service.propose(db, did, users["buyer"].id)
    service.sign(db, did, users["buyer"].id)
    service.sign(db, did, users["seller"].id)
    api.arbiter_respond(db, did, users["arbiter"].id, True, pubkey=parties["arbiter"].pub)
    with pytest.raises(BadRequest):  # a mainnet payout address on a regtest deal is refused
        service.set_pubkey(db, did, users["buyer"].id, parties["buyer"].pub, "bc1qar0srrr7xfkvy5l643lydnw9re59gtzzwf5mdq")
    service.set_pubkey(db, did, users["buyer"].id, parties["buyer"].pub, parties["buyer"].address)
    deal = service.set_pubkey(db, did, users["seller"].id, parties["seller"].pub, parties["seller"].address)
    api.fund(db, did, users["buyer"].id)
    return did, deal, users, parties


@pytest.fixture
def live_escrow(rpc):
    watcher, coord = providers.bitcoin_core_providers(URL, USER, PASSWORD, "regtest", 2.0, 1,
                                                      wallet=f"agora-watch-{secrets.token_hex(3)}")
    fee = rpc.call("getnewaddress", "agora-fee", "bech32", wallet="miner")
    providers.set_providers(watcher=watcher, psbt=coord)
    compliance.set_config(compliance.EscrowConfig(btc_fee_address=fee))  # production defaults otherwise
    yield fee
    providers.set_providers()
    compliance.set_config()


def test_escrow_deal_release_then_dispute_refund_on_regtest(db, make_user, client, rpc, live_escrow):
    did, deal, users, parties = _crypto_deal(db, make_user, rpc)
    buyer, seller, arb = users["buyer"], users["seller"], users["arbiter"]
    assert service.check_chain_funding(db, did, buyer.id).state == "accepted"  # nothing on chain yet
    fund(rpc, deal.address, 100_000)
    assert service.check_chain_funding(db, did, buyer.id).state == "accepted"  # unconfirmed does not count
    mine(rpc)
    assert service.check_chain_funding(db, did, seller.id).state == "funded"

    # milestone 1: seller delivers, buyer approves, both sign in their own wallets through the HTTP routes
    m1, m2 = service.milestones(db, did)
    service.deliver(db, did, m1.id, seller.id)
    m1 = settlement.approve_release(db, did, m1.id, buyer.id)
    assert m1.state == "releasing" and providers.get_psbt_coordinator().signers(m1.payout["psbt_id"]) == set()
    db.commit()
    spend = client.get(f"/v1/escrow/deals/{did}/milestones/{m1.id}/psbt", headers=auth(buyer)).json()
    assert spend["needs"] == ["buyer", "seller"] and spend["summary"]["outputs"]["agora_fee"] == 1_800
    unsigned = spend["psbt"]
    others = [parties["seller"].pub, parties["arbiter"].pub]
    bad = client.post(f"/v1/escrow/deals/{did}/milestones/{m1.id}/cosign", headers=auth(buyer),
                      json={"psbt": unsigned})
    assert bad.status_code == 400  # an unsigned PSBT is refused
    r = client.post(f"/v1/escrow/deals/{did}/milestones/{m1.id}/cosign", headers=auth(buyer),
                    json={"psbt": parties["buyer"].sign_in_core(rpc, unsigned, others)})
    assert r.status_code == 200, r.text
    r = client.post(f"/v1/escrow/deals/{did}/milestones/{m1.id}/cosign", headers=auth(seller),
                    json={"psbt": parties["seller"].sign_embit(unsigned)})
    assert r.status_code == 200, r.text
    db.expire_all()
    m1 = service.milestones(db, did)[0]
    assert m1.state == "released" and m1.payout["txid"]
    assert providers.get_chain_watcher().funded_amount(deal.address, 0) == 40_000  # change back to escrow
    mine(rpc)
    assert providers.get_chain_watcher().confirmations(m1.payout["txid"]) == 1
    paid_seller = received(rpc, parties["seller"].address)
    assert 0 < 60_000 - 1_800 - paid_seller < 2_000  # minus the network fee only
    assert received(rpc, live_escrow) == 1_800

    # milestone 2: dispute, the named arbiter refunds the buyer; arbiter + buyer sign; Agora signs nothing
    settlement.open_dispute(db, did, buyer.id, "milestone 2 never arrived")
    api.arbiter_decide(db, did, arb.id, "refund_buyer")
    m2 = service.milestones(db, did)[1]
    assert m2.payout["outcome"] == "dispute_buyer_wins"
    unsigned = settlement.spend_for_signing(db, did, m2.id, arb.id)["psbt"]
    with pytest.raises(BadRequest):
        settlement.cosign(db, did, m2.id, arb.id, parties["buyer"].sign_embit(unsigned))  # wrong key for role
    settlement.cosign(db, did, m2.id, arb.id, parties["arbiter"].sign_embit(unsigned))
    m2 = settlement.cosign(db, did, m2.id, buyer.id, parties["buyer"].sign_in_core(
        rpc, unsigned, [parties["seller"].pub, parties["arbiter"].pub]))
    assert m2.state == "refunded" and service.get_deal(db, did).state == "closed"
    mine(rpc)
    assert providers.get_chain_watcher().confirmations(m2.payout["txid"]) == 1
    assert providers.get_chain_watcher().funded_amount(deal.address, 0) == 0
    assert 0 < 40_000 - received(rpc, parties["buyer"].address) < 2_000
