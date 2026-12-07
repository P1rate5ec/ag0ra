"""Harness helper for web/e2e/escrow.live.mjs (scripts/live_escrow.sh). Plays the parts outside Agora: each person's
own Bitcoin wallet (regtest, worthless coins) and the card processor's webhook (stripe-mock has no state, so the
harness signs the payment_intent.succeeded event with the test webhook secret, as Stripe would).
Never touches a real network, account or key. State (regtest private keys) lives in $LIVE_ESCROW_STATE.

  keygen <role>                         -> prints JSON {pubkey, payout_address}
  fund <address> <sats>                 -> pays the address from the miner wallet and mines 1 block
  sign <role> <psbt_in> <psbt_out>      -> signs with that role's key in a throwaway Bitcoin Core wallet
  mine [n]                              -> mines n blocks
  card-paid <api> <hold_ref> <account> <deal_id>  -> posts a signed payment_intent.succeeded webhook
  stripe-checkout-paid <api> <checkout_id> <amount_minor> <currency>  -> payments: signed checkout.session.completed
  btcpay-pay <checkout_url>             -> payments: pays a BTCPay invoice from the miner wallet, mines 6 blocks
  serve <port>                          -> the same commands over HTTP (POST /run {"cmd", "args"}), plus a read-only
                                           `sql` query, for the test server (infra/deploy/test-server/e2e.sh escrow)
On the test server it runs in the API image, so the node URL, RPC login and webhook secret come from the API's own
AGORA_ESCROW_* settings; the chain is still asserted to be regtest before any coin moves.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sys
import time
import urllib.request
from base64 import b64encode
from pathlib import Path

from embit import ec
from embit.networks import NETWORKS

RPC = os.environ.get("LIVE_ESCROW_BTC_RPC") or os.environ.get("AGORA_ESCROW_BTC_RPC_URL") or "http://127.0.0.1:58201"
# the local harness node's fixed test password unless this runs next to a configured API (test server)
AUTH = b64encode((os.environ.get("AGORA_ESCROW_BTC_RPC_USER", "agora") + ":" + os.environ.get(
    "AGORA_ESCROW_BTC_RPC_PASSWORD", "regtest-only-not-a-secret")).encode()).decode()
STATE = Path(os.environ.get("LIVE_ESCROW_STATE", "/tmp/agora-review2/btc"))
WHSEC = os.environ.get("AGORA_ESCROW_STRIPE_WEBHOOK_SECRET") or "whsec_test_only_not_a_secret"
NET = NETWORKS["regtest"]


def rpc(method: str, *params, wallet: str | None = None):
    url = RPC + (f"/wallet/{wallet}" if wallet else "")
    req = urllib.request.Request(url, json.dumps({"jsonrpc": "1.0", "id": "e2e", "method": method,
                                                  "params": list(params)}).encode(),
                                 {"Authorization": f"Basic {AUTH}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            out = json.load(r)
    except urllib.error.HTTPError as e:
        out = json.load(e)
    if out.get("error"):
        raise SystemExit(f"rpc {method}: {out['error']}")
    return out["result"]


def miner() -> str:
    assert rpc("getblockchaininfo")["chain"] == "regtest"  # never anything else
    if "miner" not in rpc("listwallets"):
        try:
            rpc("loadwallet", "miner")
        except SystemExit:
            rpc("createwallet", "miner")
    if rpc("getbalance", wallet="miner") < 1:
        rpc("generatetoaddress", 101, rpc("getnewaddress", wallet="miner"))
    return "miner"


def keygen(role: str) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    key = ec.PrivateKey(secrets.token_bytes(32))
    (STATE / f"{role}.wif").write_text(key.wif(NET))
    miner()
    print(json.dumps({"pubkey": key.get_public_key().sec().hex(),
                      "payout_address": rpc("getnewaddress", "", "bech32", wallet="miner")}))


def fund(address: str, sats: str) -> None:
    miner()
    txid = rpc("sendtoaddress", address, f"{int(sats) / 1e8:.8f}", wallet="miner")
    rpc("generatetoaddress", 1, rpc("getnewaddress", wallet="miner"))
    print(json.dumps({"txid": txid}))


def sign(role: str, psbt_in: str, psbt_out: str) -> None:
    """Import wsh(sortedmulti(2, <my WIF>, <other pubkeys>)) into a blank wallet and let Core sign (as a person would
    in their own wallet). The other two keys come from the PSBT's witness script."""
    from embit.psbt import PSBT

    psbt_b64 = Path(psbt_in).read_text().strip()
    wif = (STATE / f"{role}.wif").read_text().strip()
    mine = ec.PrivateKey.from_wif(wif).get_public_key().sec().hex()
    ws = PSBT.from_string(psbt_b64).inputs[0].witness_script.data
    keys = [ws[2 + 34 * k:35 + 34 * k].hex() for k in range(3)]  # OP_2 (0x21 <33-byte key>) x3 OP_3 OP_CHECKMULTISIG
    others = [k for k in keys if k != mine]
    assert len(others) == 2, f"my key is not in the spend's witness script ({keys})"
    name = f"{role}-{secrets.token_hex(4)}"
    rpc("createwallet", name, False, True)
    desc = f"wsh(sortedmulti(2,{wif},{','.join(others)}))"
    desc += "#" + rpc("getdescriptorinfo", desc)["checksum"]
    assert rpc("importdescriptors", [{"desc": desc, "timestamp": "now"}], wallet=name)[0]["success"]
    res = rpc("walletprocesspsbt", psbt_b64, True, "ALL", True, False, wallet=name)
    rpc("unloadwallet", name)
    Path(psbt_out).write_text(res["psbt"])
    print(json.dumps({"signed": True}))


def card_paid(api: str, hold_ref: str, account: str, deal_id: str) -> None:
    body = json.dumps({"id": f"evt_{secrets.token_hex(6)}", "type": "payment_intent.succeeded", "account": account,
                       "data": {"object": {"id": hold_ref, "object": "payment_intent",
                                           "metadata": {"deal_id": deal_id}}}}).encode()
    ts = int(time.time())
    sig = f"t={ts},v1={hmac.new(WHSEC.encode(), f'{ts}.'.encode() + body, hashlib.sha256).hexdigest()}"
    req = urllib.request.Request(f"{api}/v1/escrow/webhooks/card", body,
                                 {"Stripe-Signature": sig, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        print(r.read().decode())


def stripe_checkout_paid(api: str, checkout_id: str, amount: str, currency: str) -> None:
    """Payments module: the card processor's checkout.session.completed for a wallet top-up (stripe-mock keeps no
    state), signed with the payments webhook secret as Stripe would."""
    secret = os.environ.get("AGORA_PAYMENTS_STRIPE_WEBHOOK_SECRET") or WHSEC
    body = json.dumps({"id": f"evt_{secrets.token_hex(6)}", "type": "checkout.session.completed",
                       "data": {"object": {"id": f"cs_test_{secrets.token_hex(8)}", "object": "checkout.session",
                                           "client_reference_id": checkout_id, "payment_status": "paid",
                                           "amount_total": int(amount), "currency": currency.lower(),
                                           "metadata": {"agora_checkout_id": checkout_id}}}}).encode()
    ts = int(time.time())
    sig = f"t={ts},v1={hmac.new(secret.encode(), f'{ts}.'.encode() + body, hashlib.sha256).hexdigest()}"
    req = urllib.request.Request(f"{api}/v1/payments/webhooks/stripe", body,
                                 {"Stripe-Signature": sig, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        print(r.read().decode())


def btcpay_pay(checkout_url: str) -> None:
    """Pay a BTCPay invoice (the checkout link's last part is its id) from the regtest miner wallet and mine 6 blocks;
    BTCPay then posts its own signed InvoiceSettled webhook to Agora. Uses the API's own BTCPay settings."""
    base, sid = os.environ["AGORA_PAYMENTS_BTCPAY_URL"].rstrip("/"), os.environ["AGORA_PAYMENTS_BTCPAY_STORE_ID"]
    inv = checkout_url.rstrip("/").rsplit("/", 1)[-1]
    req = urllib.request.Request(f"{base}/api/v1/stores/{sid}/invoices/{inv}/payment-methods",
                                 headers={"Authorization": f"token {os.environ['AGORA_PAYMENTS_BTCPAY_API_KEY']}"})
    with urllib.request.urlopen(req, timeout=30) as r:
        btc = next(m for m in json.load(r) if m["paymentMethodId"] == "BTC-CHAIN")
    miner()
    txid = rpc("sendtoaddress", btc["destination"], btc["due"], wallet="miner")
    rpc("generatetoaddress", 6, rpc("getnewaddress", wallet="miner"))
    print(json.dumps({"txid": txid, "due": btc["due"]}))


def mine(n: str = "1") -> None:
    miner()
    rpc("generatetoaddress", int(n), rpc("getnewaddress", wallet="miner"))


COMMANDS = {"keygen": keygen, "fund": fund, "sign": sign, "card-paid": card_paid, "mine": mine,
            "stripe-checkout-paid": stripe_checkout_paid, "btcpay-pay": btcpay_pay}


def sql(query: str) -> None:
    """One read-only query on the API's database (test server walk checks); rows as `a|b` lines like psql -tA."""
    from sqlalchemy import create_engine, text

    if not query.lstrip().lower().startswith("select"):
        raise SystemExit("select only")
    with create_engine(os.environ["AGORA_DATABASE_URL"]).connect() as c:
        c.execute(text("SET TRANSACTION READ ONLY"))
        print("\n".join("|".join("" if v is None else str(v) for v in row) for row in c.execute(text(query))))


def serve(port: str) -> None:
    import contextlib
    import io
    import tempfile
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # {"cmd", "args"}; sign takes the PSBT text and returns the signed PSBT text
            req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            cmd, args = req["cmd"], [str(a) for a in req.get("args", [])]
            out, code = io.StringIO(), 200
            try:
                with contextlib.redirect_stdout(out):
                    if cmd == "sign":
                        d = Path(tempfile.mkdtemp())
                        (d / "in").write_text(args[1])
                        sign(args[0], str(d / "in"), str(d / "out"))
                        out = io.StringIO((d / "out").read_text())
                    elif cmd == "sql":
                        sql(args[0])
                    else:
                        COMMANDS[cmd](*args)
            except BaseException as e:  # noqa: BLE001 - report every failure (SystemExit too) to the walk
                out, code = io.StringIO(f"{cmd}: {e}"), 500
            body = out.getvalue().strip().encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    ThreadingHTTPServer(("0.0.0.0", int(port)), Handler).serve_forever()


if __name__ == "__main__":
    cmd, *args = sys.argv[1:]
    {**COMMANDS, "serve": serve, "sql": sql}[cmd](*args)
