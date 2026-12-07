"""The real PSBT coordinator without a node: a stub UTXO source, real embit PSBTs and signatures.
(The same code runs against Bitcoin Core in tests/live/test_bitcoin_regtest_live.py.)"""
from __future__ import annotations

import hashlib

import pytest

pytest.importorskip("embit")

from embit import ec
from embit.psbt import PSBT
from embit.transaction import Transaction

from agora.modules.escrow import bitcoin
from agora.modules.escrow.psbt import DUST_SAT, MultisigPsbtCoordinator, SpendError, address_script

KEYS = {r: ec.PrivateKey(hashlib.sha256(r.encode()).digest()) for r in ("buyer", "seller", "arbiter")}
PUBS = {r: k.get_public_key().sec().hex() for r, k in KEYS.items()}
OUT = bitcoin.escrow_output(list(PUBS.values()), "regtest")
PAY = {r: bitcoin.segwit_v0_address(hashlib.sha256(r.encode()).digest()[:20], "regtest")
       for r in ("buyer", "seller", "agora_fee")}


class StubWatcher:
    def __init__(self, utxos):
        self._utxos, self.sent = utxos, []

    def utxos(self, address, min_conf=1):
        return [u for u in self._utxos if u["confirmations"] >= min_conf]

    def raw_transaction(self, txid):
        raise LookupError("not needed offline")

    def broadcast(self, raw_hex):
        self.sent.append(raw_hex)
        return Transaction.from_string(raw_hex).txid().hex()

    def confirmations(self, txid):
        return 0


def _coord(amounts=(100_000,), conf=1):
    utxos = [{"txid": f"{i + 1:064x}", "vout": 0, "amount_sat": a, "confirmations": conf} for i, a in enumerate(amounts)]
    return MultisigPsbtCoordinator(StubWatcher(utxos), "regtest", fee_rate_sat_vb=2)


def _build(coord, outputs):
    return coord.build(OUT["descriptor"], outputs, keys=PUBS, witness_script=OUT["witness_script"],
                       address=OUT["address"], addresses=PAY)


def _signed(coord, pid, role):
    p = PSBT.from_string(coord.psbt(pid))
    p.sign_with(KEYS[role])
    return p.to_string()


def test_release_two_of_three_and_witness_layout():
    coord = _coord()
    pid = _build(coord, {"seller": 97_000, "agora_fee": 3_000})
    s = coord.summary(pid)
    assert s["outputs"]["agora_fee"] == 3_000 and s["outputs"]["seller"] == 97_000 - s["miner_fee"]
    coord.add_signature(pid, "seller", _signed(coord, pid, "seller"))
    with pytest.raises(PermissionError):
        coord.finalize(pid)
    coord.add_signature(pid, "buyer", _signed(coord, pid, "buyer"))
    txid = coord.finalize(pid)
    tx = Transaction.from_string(coord.watcher.sent[0])
    assert tx.txid().hex() == txid and coord.finalize(pid) == txid and len(coord.watcher.sent) == 1
    wit = tx.vin[0].witness.items
    assert wit[0] == b"" and len(wit) == 4 and wit[3].hex() == OUT["witness_script"]
    assert sum(o.value for o in tx.vout) + s["miner_fee"] == 100_000


def test_signature_checks():
    coord = _coord()
    pid = _build(coord, {"buyer": 100_000})
    with pytest.raises(SpendError):
        coord.add_signature(pid, "buyer")  # no PSBT
    with pytest.raises(SpendError):
        coord.add_signature(pid, "buyer", coord.psbt(pid))  # unsigned
    with pytest.raises(SpendError):
        coord.add_signature(pid, "arbiter", _signed(coord, pid, "buyer"))  # wrong key
    with pytest.raises(SpendError):
        coord.add_signature(pid, "agora", _signed(coord, pid, "buyer"))  # Agora holds no key
    other = _coord()
    pid2 = _build(other, {"buyer": 99_000, "seller": 1_000})
    with pytest.raises(SpendError):
        coord.add_signature(pid, "buyer", _signed(other, pid2, "buyer"))  # a different transaction
    with pytest.raises(SpendError):
        coord.add_signature(pid, "buyer", "not-a-psbt")


def test_partial_spend_returns_change_and_reserves_inputs():
    coord = _coord()
    pid = _build(coord, {"seller": 58_200, "agora_fee": 1_800})
    tx = PSBT.from_string(coord.psbt(pid)).tx
    change = [o for o in tx.vout if o.script_pubkey.data == address_script(OUT["address"], "regtest")]
    assert change and change[0].value == 40_000
    with pytest.raises(SpendError):  # the only UTXO is taken by the pending spend
        _build(coord, {"buyer": 40_000})


def test_policy_limits():
    with pytest.raises(SpendError):
        _build(_coord(conf=0), {"seller": 1_000})  # unconfirmed funds are not spendable
    with pytest.raises(SpendError):
        _build(_coord(), {"seller": 200_000})  # more than the escrow holds
    coord = _coord()
    pid = _build(coord, {"seller": 99_800, "agora_fee": 200})  # sub-dust fee output dropped to miners
    assert coord.summary(pid)["dropped_dust"] == {"agora_fee": 200} and DUST_SAT > 200
    bad = dict(PAY, seller="bc1qar0srrr7xfkvy5l643lydnw9re59gtzzwf5mdq")
    with pytest.raises(SpendError):
        _coord().build(OUT["descriptor"], {"seller": 1_000}, keys=PUBS, witness_script=OUT["witness_script"],
                       address=OUT["address"], addresses=bad)
    with pytest.raises(SpendError):
        _build(_coord(), {"nobody": 1_000})  # no payout address for that role
