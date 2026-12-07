"""Signed job envelopes between the control plane (API) and a separate execution worker.

The API holds an Ed25519 private key; the worker holds only the public key, so reading the worker's configuration
does not let anyone forge jobs. Every call to the worker (provision, stage, run, read_output, destroy) is an envelope
`{"v": 1, "op", "job_id", "iat", "exp", "body", "sig"}`; `sig` covers the canonical JSON of everything else. The
`run` body is the job spec: input hashes, code hash, image, output schema (+ hash), limits and budget.
The worker verifies signature, expiry, single use (job_id) and every hash before it acts.

Key generation for operators: `python -m agora.modules.neutralground.jobspec keygen`.
"""
from __future__ import annotations

import base64
import hashlib
import json
import sys
import time

from agora.core.ids import new_id

OPS = ("provision", "stage", "run", "read_output", "destroy")
CLOCK_SKEW_S = 60


class JobSpecError(ValueError):
    pass


def canonical(obj: object) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def code_hash(command: list[str]) -> str:
    return sha256_hex(canonical(list(command)))


def schema_hash(schema: dict) -> str:
    return sha256_hex(canonical(schema))


def _private(key_b64: str):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    raw = base64.b64decode(key_b64)
    if len(raw) != 32:
        raise JobSpecError("job signing key must be 32 raw bytes (base64)")
    return Ed25519PrivateKey.from_private_bytes(raw)


def _public(key_b64: str):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    raw = base64.b64decode(key_b64)
    if len(raw) != 32:
        raise JobSpecError("job verify key must be 32 raw bytes (base64)")
    return Ed25519PublicKey.from_public_bytes(raw)


def generate_keypair() -> tuple[str, str]:
    """(private seed b64, public key b64)."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    k = Ed25519PrivateKey.generate()
    priv = k.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    pub = k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(priv).decode(), base64.b64encode(pub).decode()


def sign(op: str, body: dict, signing_key_b64: str, ttl_s: int, now: float | None = None) -> dict:
    if op not in OPS:
        raise JobSpecError(f"unknown op {op!r}")
    iat = int(now if now is not None else time.time())
    env = {"v": 1, "op": op, "job_id": new_id("job"), "iat": iat, "exp": iat + int(ttl_s), "body": body}
    env["sig"] = base64.b64encode(_private(signing_key_b64).sign(canonical(env))).decode()
    return env


def verify(env: dict, verify_key_b64: str, max_ttl_s: int, now: float | None = None) -> dict:
    """Check signature, version, op and time window. Returns the envelope (without `sig`). Raises JobSpecError."""
    from cryptography.exceptions import InvalidSignature

    if not isinstance(env, dict) or not isinstance(env.get("sig"), str):
        raise JobSpecError("unsigned envelope")
    unsigned = {k: v for k, v in env.items() if k != "sig"}
    try:
        _public(verify_key_b64).verify(base64.b64decode(env["sig"]), canonical(unsigned))
    except (InvalidSignature, ValueError) as exc:
        raise JobSpecError("bad signature") from exc
    if unsigned.get("v") != 1 or unsigned.get("op") not in OPS or not isinstance(unsigned.get("body"), dict):
        raise JobSpecError("bad envelope")
    t = now if now is not None else time.time()
    iat, exp = unsigned.get("iat"), unsigned.get("exp")
    if not isinstance(iat, int) or not isinstance(exp, int):
        raise JobSpecError("bad envelope times")
    if exp < t:
        raise JobSpecError("envelope expired")
    if iat > t + CLOCK_SKEW_S or exp - iat > max_ttl_s or exp <= iat:
        raise JobSpecError("envelope time window refused")
    return unsigned


def run_body(ref: str, run_id: str, command: list[str], image: str, inputs: dict[str, list[str]], exact: bool,
             output_schema: dict, timeout_s: int) -> dict:
    """The signed job spec for one run (budget: exactly one run of at most timeout_s, bounded output)."""
    return {"ref": ref, "run_id": run_id, "command": list(command), "code_sha256": code_hash(command), "image": image,
            "inputs": {k: sorted(v) for k, v in inputs.items()}, "inputs_exact": exact,
            "output_schema": output_schema, "output_schema_sha256": schema_hash(output_schema),
            "limits": {"timeout_s": int(timeout_s)},
            "budget": {"max_runs": 1, "max_wall_s": int(timeout_s),
                       "max_output_bytes": int(output_schema.get("max_total_bytes", 0))}}


if __name__ == "__main__":  # pragma: no cover - operator helper
    if sys.argv[1:] == ["keygen"]:
        priv, pub = generate_keypair()
        print(f"AGORA_NEUTRALGROUND_JOB_SIGNING_KEY={priv}   # API host only\n"
              f"AGORA_NEUTRALGROUND_JOB_VERIFY_KEY={pub}    # execution worker host")
    else:
        print("usage: python -m agora.modules.neutralground.jobspec keygen")
