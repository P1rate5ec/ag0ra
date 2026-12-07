"""Real BIP-174 PSBT coordinator for the non-custodial 2-of-3 P2WSH escrow (buyer, seller, named arbiter).

Agora holds NO private key and never signs. It only:
1. builds an unsigned PSBT spending the escrow address's UTXOs to the outputs the deal rules allow,
2. hands it to each signer, who signs in their OWN wallet (any PSBT wallet: Bitcoin Core, Sparrow, a hardware
   wallet), and accepts the returned PSBT only if it is the same transaction and carries a valid ECDSA
   signature (SIGHASH_ALL) by that role's registered public key,
3. assembles the witness once two required roles have signed and broadcasts through the node.

Uses `embit` (pip extra `bitcoin`; it bundles libsecp256k1) for PSBT parsing, BIP-143 sighashes and signature
checks. Proven end to end against Bitcoin Core 27 in regtest (`tests/live/test_bitcoin_regtest_live.py`): Core
re-validates every transaction (`testmempoolaccept`) before it is sent. NOT reviewed by an external Bitcoin
security reviewer yet; mainnet use is blocked on that and on the payments lawyer (docs/NEEDS_HUMAN.md).

Policy choices (docs/ASSUMPTIONS.md): the miner fee comes out of the largest party output; party outputs below
the dust limit are dropped into the miner fee and reported in `summary()["dropped_dust"]`; any amount left at
the escrow address after the requested outputs is returned to the same address as change.
PSBTs live in memory (`self.spends`): after a restart a pending spend is rebuilt and re-signed (no money is lost,
signatures are). Persisting them is listed in the README.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from typing import Any

from agora.core.ids import new_id

from . import bitcoin
from .chain import CoreChainWatcher

log = logging.getLogger("agora.escrow.psbt")
DUST_SAT = 546  # conservative (P2PKH dust); P2WPKH dust is 294
_NET = {"mainnet": "main", "testnet": "test", "regtest": "regtest"}
SIGHASH_ALL = 1


class SpendError(ValueError):
    """The spend cannot be built or the signature is not acceptable."""


def _embit() -> Any:
    try:
        import embit  # noqa: F401
    except ImportError as exc:  # pragma: no cover - depends on the optional extra
        raise RuntimeError("install agora-services[bitcoin] (embit) to use the real PSBT coordinator") from exc
    from embit import ec, psbt, script, transaction

    return ec, psbt, script, transaction


def address_script(address: str, network: str) -> bytes:
    """scriptPubKey for `address`, refusing addresses of another network."""
    from embit import base58, networks
    from embit.script import address_to_scriptpubkey

    net = networks.NETWORKS[_NET[network]]
    a = address.strip()
    if a.lower().startswith(net["bech32"] + "1"):
        pass
    else:
        try:
            ver = base58.decode_check(a)[:1]
        except Exception as exc:
            raise SpendError("not a Bitcoin address") from exc
        if ver not in (net["p2pkh"], net["p2sh"]):
            raise SpendError(f"address is not for {network}")
    try:
        return address_to_scriptpubkey(a).data
    except Exception as exc:
        raise SpendError("not a Bitcoin address") from exc


def _out_vbytes(spk: bytes) -> int:
    return 8 + 1 + len(spk)


@dataclass
class Spend:
    psbt_b64: str
    keys: dict[str, str]  # role -> compressed public key hex
    witness_script: str
    address: str
    outputs: dict[str, int]
    miner_fee: int
    dropped_dust: dict[str, int] = field(default_factory=dict)
    sigs: set[str] = field(default_factory=set)
    txid: str | None = None


class MultisigPsbtCoordinator:
    """`PsbtCoordinator` (providers.py) for real: signatures come in as signed PSBTs from the signers' wallets."""

    name = "bitcoin_psbt"
    needs_wallet_signatures = True

    def __init__(self, watcher: CoreChainWatcher, network: str = "regtest", fee_rate_sat_vb: float = 2.0,
                 min_conf: int = 1) -> None:
        if network not in _NET:
            raise ValueError("unknown network")
        self.watcher, self.network, self.fee_rate, self.min_conf = watcher, network, fee_rate_sat_vb, min_conf
        self.spends: dict[str, Spend] = {}

    # --- build --------------------------------------------------------------------------------------
    def _reserved(self) -> set[tuple[str, int]]:
        _, psbt_m, _, _ = _embit()
        out: set[tuple[str, int]] = set()
        for s in self.spends.values():
            if s.txid is None:
                for vin in psbt_m.PSBT.from_string(s.psbt_b64).tx.vin:
                    out.add((vin.txid.hex(), vin.vout))
        return out

    def build(self, descriptor: str, outputs: dict[str, int], *, keys: dict[str, str | None] | None = None,
              witness_script: str | None = None, address: str | None = None,
              addresses: dict[str, str | None] | None = None, **_: Any) -> str:
        _, psbt_m, script_m, tx_m = _embit()
        keys = {r: k for r, k in (keys or {}).items() if k}
        if len(keys) != 3 or not witness_script or not address:
            raise SpendError("the deal needs all three public keys and its escrow address")
        ws = bitcoin.sorted_multisig_script(list(keys.values()))
        if ws.hex() != witness_script or bitcoin.p2wsh_address(ws, self.network) != address:
            raise SpendError("escrow script does not match the registered keys")
        wanted = {r: int(a) for r, a in outputs.items() if int(a) > 0}
        spks: dict[str, bytes] = {}
        for role in wanted:
            dest = (addresses or {}).get(role)
            if not dest:
                raise SpendError(f"no payout address registered for {role}")
            spks[role] = address_script(dest, self.network)
        reserved = self._reserved()
        utxos = [u for u in self.watcher.utxos(address, self.min_conf) if (u["txid"], u["vout"]) not in reserved]
        total_in = sum(u["amount_sat"] for u in utxos)
        need = sum(wanted.values())
        if not utxos or total_in < need:
            raise SpendError(f"escrow address holds {total_in} sat (confirmed, unreserved); this spend needs {need}")
        escrow_spk = address_script(address, self.network)
        change = total_in - need
        beneficiary = max(wanted, key=lambda r: (wanted[r], r))
        dropped = {r: a for r, a in wanted.items() if a < DUST_SAT and r != beneficiary}
        pay = {r: a for r, a in wanted.items() if r not in dropped}
        spk_list = [spks[r] for r in pay] + ([escrow_spk] if change >= DUST_SAT else [])
        # P2WSH 2-of-3 input: 41 vB non-witness + (1+1+73+73+1+106)/4 witness ~ 105 vB
        vsize = 11 + 105 * len(utxos) + sum(_out_vbytes(s) for s in spk_list)
        fee = math.ceil(vsize * self.fee_rate) + sum(dropped.values())
        if change and change < DUST_SAT:  # leftover too small to return: it goes to the beneficiary
            pay[beneficiary] += change
            change = 0
        pay[beneficiary] -= fee - sum(dropped.values())
        if pay[beneficiary] < DUST_SAT:
            raise SpendError("amount too small to cover the network fee")
        vin = [tx_m.TransactionInput(bytes.fromhex(u["txid"]), u["vout"], sequence=0xFFFFFFFD) for u in utxos]
        vout = [tx_m.TransactionOutput(a, script_m.Script(spks[r])) for r, a in pay.items()]
        if change:
            vout.append(tx_m.TransactionOutput(change, script_m.Script(escrow_spk)))
        p = psbt_m.PSBT(tx_m.Transaction(version=2, vin=vin, vout=vout, locktime=0))
        for i, u in enumerate(utxos):
            p.inputs[i].witness_utxo = tx_m.TransactionOutput(u["amount_sat"], script_m.Script(escrow_spk))
            p.inputs[i].witness_script = script_m.Script(ws)
            try:
                p.inputs[i].non_witness_utxo = tx_m.Transaction.from_string(self.watcher.raw_transaction(u["txid"]))
            except Exception:  # noqa: BLE001 - optional (hardware wallets want it; segwit signing does not)
                log.info("no previous transaction for input %s; PSBT has witness_utxo only", i)
        pid = new_id("psbt")
        self.spends[pid] = Spend(p.to_string(), dict(keys), ws.hex(), address, pay, fee, dropped)
        return pid

    # --- signatures ---------------------------------------------------------------------------------
    def psbt(self, psbt_id: str) -> str:
        """The PSBT (base64) to hand to a signer's wallet."""
        return self._get(psbt_id).psbt_b64

    def summary(self, psbt_id: str) -> dict[str, Any]:
        s = self._get(psbt_id)
        return {"outputs": dict(s.outputs), "miner_fee": s.miner_fee, "dropped_dust": dict(s.dropped_dust),
                "signers": sorted(s.sigs), "txid": s.txid}

    def _get(self, psbt_id: str) -> Spend:
        if psbt_id not in self.spends:
            raise SpendError("unknown spend; rebuild it")
        return self.spends[psbt_id]

    def add_signature(self, psbt_id: str, signer_role: str, signed_psbt: str | None = None) -> None:
        """Accept `signer_role`'s signatures from `signed_psbt` after checking every one. Agora never signs."""
        ec, psbt_m, _, _ = _embit()
        s = self._get(psbt_id)
        if s.txid:
            return
        if signer_role not in s.keys:
            raise SpendError(f"{signer_role} holds no key for this escrow")
        if not signed_psbt:
            raise SpendError("send the PSBT signed by your own wallet")
        try:
            theirs = psbt_m.PSBT.from_string(signed_psbt.strip())
        except Exception as exc:
            raise SpendError("not a valid PSBT") from exc
        ours = psbt_m.PSBT.from_string(s.psbt_b64)
        if theirs.tx.txid() != ours.tx.txid() or len(theirs.inputs) != len(ours.inputs):
            raise SpendError("the signed PSBT is not the transaction Agora prepared")
        pub = ec.PublicKey.parse(bytes.fromhex(s.keys[signer_role]))
        for i, inp in enumerate(theirs.inputs):
            sig = inp.partial_sigs.get(pub)
            if sig is None:
                raise SpendError(f"input {i} carries no signature by the {signer_role} key")
            if sig[-1] != SIGHASH_ALL:
                raise SpendError("only SIGHASH_ALL signatures are accepted")
            try:
                ok = pub.verify(ec.Signature.parse(sig[:-1]), ours.sighash(i, sighash=SIGHASH_ALL))
            except Exception:  # noqa: BLE001
                ok = False
            if not ok:
                raise SpendError(f"input {i}: signature does not verify")
            ours.inputs[i].partial_sigs[pub] = sig
        s.psbt_b64 = ours.to_string()
        s.sigs.add(signer_role)

    def signers(self, psbt_id: str) -> set[str]:
        return set(self._get(psbt_id).sigs)

    # --- finalise + broadcast -----------------------------------------------------------------------
    def final_transaction(self, psbt_id: str) -> str:
        """Raw signed transaction (hex): witness = <empty> <sig>... <witness script>, sigs in script key order."""
        ec, psbt_m, script_m, tx_m = _embit()
        s = self._get(psbt_id)
        if len(s.sigs) < 2:
            raise PermissionError("2 of 3 signatures required")
        p = psbt_m.PSBT.from_string(s.psbt_b64)
        tx = tx_m.Transaction.parse(p.tx.serialize())
        ws = bytes.fromhex(s.witness_script)
        order = [ec.PublicKey.parse(ws[2 + 34 * k: 2 + 34 * k + 33]) for k in range(3)]  # BIP-67 sorted keys
        signer_pubs = {ec.PublicKey.parse(bytes.fromhex(s.keys[r])) for r in s.sigs}
        for i, inp in enumerate(p.inputs):
            sigs = [inp.partial_sigs[k] for k in order if k in signer_pubs and k in inp.partial_sigs][:2]
            if len(sigs) < 2:
                raise PermissionError(f"input {i} lacks two signatures")
            tx.vin[i].witness = script_m.Witness([b"", *sigs, ws])
        return tx.serialize().hex()

    def finalize(self, psbt_id: str) -> str:
        """Broadcast once two roles signed. Idempotent: returns the same txid when called again."""
        s = self._get(psbt_id)
        if s.txid:
            return s.txid
        s.txid = self.watcher.broadcast(self.final_transaction(psbt_id))
        return s.txid

    def confirmations(self, psbt_id: str) -> int:
        s = self._get(psbt_id)
        return self.watcher.confirmations(s.txid) if s.txid else -1
