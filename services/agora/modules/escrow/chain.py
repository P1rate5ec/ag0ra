"""Real chain watcher for the 2-of-3 escrow address, backed by a Bitcoin Core node over JSON-RPC.

Watch-only and keyless: the node gets a wallet created with `disable_private_keys=true` into which the escrow
ADDRESSES are imported (public data). Nothing here can sign or spend. Proven against Bitcoin Core 27 in regtest
(`tests/live/test_bitcoin_regtest_live.py`). Mainnet/testnet use is NOT approved: it needs the payments lawyer
(COMPLIANCE.md) and an external review of this code and `psbt.py`.

Amounts: Bitcoin Core reports BTC as JSON decimals; they are parsed as `Decimal` and converted to integer
satoshis exactly (never through float).
"""
from __future__ import annotations

import json
import time
from decimal import Decimal
from typing import Any

import httpx

SATS_PER_BTC = 100_000_000


class RpcError(RuntimeError):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(f"bitcoind RPC error {code}: {message}")
        self.code, self.message = code, message


class BroadcastRejected(RuntimeError):
    """The node refused the transaction (testmempoolaccept / sendrawtransaction)."""


def btc_to_sats(value: Any) -> int:
    sats = Decimal(str(value)) * SATS_PER_BTC
    if sats != sats.to_integral_value():
        raise ValueError(f"amount {value} has sub-satoshi precision")
    return int(sats)


class BitcoinRpc:
    """Minimal JSON-RPC client. `url` like http://127.0.0.1:18443; credentials come from config, never code."""

    def __init__(self, url: str, user: str, password: str, timeout: float = 30.0,
                 client: httpx.Client | None = None) -> None:
        self.url = url.rstrip("/")
        self._auth = (user, password)
        self._client = client or httpx.Client(timeout=timeout)

    def call(self, method: str, *params: Any, wallet: str | None = None) -> Any:
        url = f"{self.url}/wallet/{wallet}" if wallet else self.url
        r = self._client.post(url, auth=self._auth,
                              json={"jsonrpc": "1.0", "id": "agora", "method": method, "params": list(params)})
        if r.status_code in (401, 403):
            raise RpcError(r.status_code, "unauthorised")
        try:
            data = json.loads(r.text, parse_float=Decimal)
        except ValueError as exc:
            raise RpcError(r.status_code, f"non-JSON reply: {r.text[:200]}") from exc
        if data.get("error"):
            raise RpcError(int(data["error"].get("code", -1)), str(data["error"].get("message", "")))
        return data["result"]


class CoreChainWatcher:
    """`ChainWatcher` implementation (see providers.py) plus the extra calls the PSBT coordinator needs.

    `rescan_seconds`: how far back the node rescans when an address is first imported (deal addresses are made
    shortly before funding, so a short window suffices and keeps mainnet rescans cheap).
    """

    name = "bitcoin_core"

    def __init__(self, rpc: BitcoinRpc, wallet: str = "agora-watch", rescan_seconds: int = 2 * 24 * 3600) -> None:
        self.rpc = rpc
        self.wallet = wallet
        self.rescan_seconds = rescan_seconds
        self._ready = False
        self._watched: set[str] = set()

    # --- watch-only wallet --------------------------------------------------------------------------
    def _ensure_wallet(self) -> None:
        if self._ready:
            return
        if self.wallet not in self.rpc.call("listwallets"):
            try:
                self.rpc.call("loadwallet", self.wallet)
            except RpcError as exc:
                if exc.code != -18:  # -18: wallet not found -> create it
                    raise
                # name, disable_private_keys, blank, passphrase, avoid_reuse, descriptors, load_on_startup
                self.rpc.call("createwallet", self.wallet, True, True, "", False, True, True)
        info = self.rpc.call("getwalletinfo", wallet=self.wallet)
        if info.get("private_keys_enabled"):
            raise RuntimeError(f"wallet {self.wallet!r} can hold private keys; the escrow watcher must be watch-only")
        self._ready = True

    def watch(self, address: str) -> None:
        """Import `addr(<address>)` into the watch-only wallet (idempotent)."""
        if address in self._watched:
            return
        self._ensure_wallet()
        if self.rpc.call("getaddressinfo", address, wallet=self.wallet).get("iswatchonly"):
            self._watched.add(address)
            return
        desc = self.rpc.call("getdescriptorinfo", f"addr({address})")["descriptor"]
        since = max(0, int(time.time()) - self.rescan_seconds)
        res = self.rpc.call("importdescriptors", [{"desc": desc, "timestamp": since}], wallet=self.wallet)
        if not res or not res[0].get("success"):
            raise RpcError(-4, f"importdescriptors failed: {res}")
        self._watched.add(address)

    # --- ChainWatcher -------------------------------------------------------------------------------
    def utxos(self, address: str, min_conf: int = 1) -> list[dict[str, Any]]:
        """Unspent outputs at `address` with at least `min_conf` confirmations (0 includes the mempool).

        Outputs already spent by a transaction in the mempool are excluded by the node."""
        self.watch(address)
        rows = self.rpc.call("listunspent", min_conf, 9_999_999, [address], True, wallet=self.wallet)
        return [{"txid": u["txid"], "vout": int(u["vout"]), "amount_sat": btc_to_sats(u["amount"]),
                 "confirmations": int(u.get("confirmations", 0)), "script_pubkey": u["scriptPubKey"]}
                for u in rows]

    def funded_amount(self, address: str, min_conf: int = 1) -> int:
        return sum(u["amount_sat"] for u in self.utxos(address, min_conf))

    def confirmations(self, txid: str) -> int:
        """Confirmations of a transaction (0 = in the mempool). Raises RpcError if the node does not know it."""
        try:
            return int(self.rpc.call("gettransaction", txid, True, wallet=self.wallet).get("confirmations", 0))
        except RpcError:
            return int(self.rpc.call("getrawtransaction", txid, True).get("confirmations", 0))

    def raw_transaction(self, txid: str) -> str:
        """Full previous transaction (hex), put in PSBT inputs as non_witness_utxo for hardware wallets."""
        try:
            return str(self.rpc.call("gettransaction", txid, True, wallet=self.wallet)["hex"])
        except RpcError:
            return str(self.rpc.call("getrawtransaction", txid, False))

    def is_spent(self, txid: str, vout: int) -> bool:
        """True once the output is spent by a confirmed or mempool transaction."""
        return self.rpc.call("gettxout", txid, vout, True) is None

    def broadcast(self, raw_hex: str) -> str:
        """Check with testmempoolaccept (all consensus and policy rules), then send. Returns the txid."""
        res = self.rpc.call("testmempoolaccept", [raw_hex])[0]
        if not res.get("allowed"):
            if res.get("reject-reason") == "txn-already-known":
                return str(res["txid"])
            raise BroadcastRejected(str(res.get("reject-reason") or res))
        return str(self.rpc.call("sendrawtransaction", raw_hex))
