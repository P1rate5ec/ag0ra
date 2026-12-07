"""Standalone offline verifier for an Agora seal proof bundle. Depends only on the standard library,
so a third party can copy this file and run: `python verify.py bundle.json <file-or-sha256>`.

It checks: (1) the content hash equals the bundle's sha256, (2) the local hash-chain entry recomputes and
commits to that sha256, (3) for an RFC 3161 token, that the response bytes contain the hash (full signature
checking needs `openssl ts -verify`), (4) OpenTimestamps proofs are listed for checking with the `ots` client.
"""
from __future__ import annotations

import base64
import hashlib
import json
import sys

CHAIN_DOMAIN = "agora-seal-chain/v1"


def _entry_hash(seq: int, prev_hash: str, sha256_hex: str, seal_id: str, at: str) -> str:
    return hashlib.sha256(f"{CHAIN_DOMAIN}|{seq}|{prev_hash}|{sha256_hex}|{seal_id}|{at}".encode()).hexdigest()


def verify_bundle(bundle: dict, content: bytes | None = None, sha256_hex: str | None = None) -> dict:
    """Return {"ok": bool, "checks": [{"name", "ok", "detail"}]}. Give the content or its sha256 hex."""
    checks: list[dict] = []
    expected = bundle.get("sha256", "")
    if content is not None:
        sha256_hex = hashlib.sha256(content).hexdigest()
    if sha256_hex is not None:
        checks.append({"name": "content_hash", "ok": sha256_hex.lower() == expected,
                       "detail": "content hash matches the sealed hash" if sha256_hex.lower() == expected
                       else "content hash differs from the sealed hash"})
    proofs = bundle.get("proofs") or []
    local = [p for p in proofs if p.get("method") == "local_chain"]
    for p in local:
        d = p.get("data") or {}
        recomputed = _entry_hash(int(d.get("seq", 0)), d.get("prev_hash", ""), d.get("sha256", ""),
                                 d.get("seal_id", ""), d.get("at", ""))
        ok = recomputed == d.get("entry_hash") and d.get("sha256") == expected
        checks.append({"name": "local_chain", "ok": ok,
                       "detail": f"chain entry #{d.get('seq')} at {d.get('at')} commits to the hash" if ok
                       else "chain entry does not recompute or does not commit to this hash"})
    for p in proofs:
        if p.get("method") == "rfc3161" and (p.get("data") or {}).get("tsr_b64"):
            tsr = base64.b64decode(p["data"]["tsr_b64"])
            ok = bytes.fromhex(expected) in tsr
            checks.append({"name": "rfc3161", "ok": ok,
                           "detail": "TSA token contains the hash; check its signature with `openssl ts -verify`"
                           if ok else "TSA token does not contain the hash"})
        if p.get("method") == "opentimestamps":
            checks.append({"name": "opentimestamps", "ok": p.get("status") == "complete",
                           "detail": f"status {p.get('status')}; verify with the `ots` client"})
    if not local:
        checks.append({"name": "local_chain", "ok": False, "detail": "bundle has no chain entry"})
    return {"ok": all(c["ok"] for c in checks if c["name"] in ("content_hash", "local_chain", "rfc3161")),
            "checks": checks}


def main(argv: list[str]) -> int:  # pragma: no cover - CLI wrapper
    with open(argv[1]) as fh:
        bundle = json.load(fh)
    target = argv[2]
    if len(target) == 64 and all(c in "0123456789abcdefABCDEF" for c in target):
        result = verify_bundle(bundle, sha256_hex=target)
    else:
        with open(target, "rb") as fh:
            result = verify_bundle(bundle, content=fh.read())
    print(json.dumps(result, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(sys.argv))
