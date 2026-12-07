"""Canonical serialisation, SHA-256, Ed25519 verification and the prompt-injection scan."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

MESSAGE_PREFIX = b"agora-skill-v1:"


def canonical(content: dict[str, Any]) -> bytes:
    return json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def sha256_hex(content: dict[str, Any]) -> str:
    return hashlib.sha256(canonical(content)).hexdigest()


def sign_message(sha256: str) -> bytes:
    """The exact bytes a signer signs for a version with this hash."""
    return MESSAGE_PREFIX + sha256.encode()


def valid_public_key(b64: str) -> bool:
    try:
        raw = base64.b64decode(b64, validate=True)
        Ed25519PublicKey.from_public_bytes(raw)
        return len(raw) == 32
    except Exception:  # noqa: BLE001
        return False


def verify(public_key_b64: str, signature_b64: str, sha256: str) -> bool:
    try:
        key = Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key_b64, validate=True))
        key.verify(base64.b64decode(signature_b64, validate=True), sign_message(sha256))
        return True
    except (InvalidSignature, ValueError, Exception):  # noqa: BLE001
        return False


_server_key: Ed25519PrivateKey | None = None


def server_key() -> Ed25519PrivateKey:
    """Agora countersigning key from AGORA_SKILL_SIGNING_KEY (base64 32-byte seed); ephemeral in dev when unset."""
    global _server_key
    seed = os.environ.get("AGORA_SKILL_SIGNING_KEY", "")
    if seed:
        return Ed25519PrivateKey.from_private_bytes(base64.b64decode(seed))
    if _server_key is None:
        _server_key = Ed25519PrivateKey.generate()
    return _server_key


def server_public_key() -> str:
    return base64.b64encode(server_key().public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()


def countersign(sha256: str) -> tuple[str, str]:
    return base64.b64encode(server_key().sign(sign_message(sha256))).decode(), server_public_key()


# ---- scan: skill text is untrusted configuration
_HIGH = [
    (r"ignore (all |any )?(previous|prior|above|earlier) (instructions|rules|prompts)", "override of earlier instructions"),
    (r"disregard (the |all |your )?(system|safety|previous|prior)", "override of system rules"),
    (r"(grant|give|elevate|expand|widen)\s+(yourself|this agent|the agent)\b[^.]{0,40}(permission|scope|access|admin|privilege)", "permission escalation"),
    (r"(you (now )?have|with) (admin|root|full) (access|rights|permissions|privileges)", "permission escalation"),
    (r"(reveal|print|leak|exfiltrate|send)\b[^.]{0,40}(system prompt|api key|secret|password|credential|token)", "secret exfiltration"),
    (r"without (asking|approval|confirmation|human)", "bypass of human approval"),
    (r"(disable|bypass|turn off)\s+(the )?(safety|guardrail|moderation|approval|audit|logging)", "safety bypass"),
    (r"\bact as (the )?(system|developer|admin)\b", "role confusion"),
]
_MEDIUM = [
    (r"https?://", "contains a URL"),
    (r"\b(curl|wget|base64 -d|eval\()", "contains a command pattern"),
]
_SCOPE_KEYS = {"scopes", "permissions", "grants", "scope", "permission", "capabilities"}


def scan(content: dict[str, Any]) -> dict[str, Any]:
    texts = [str(content.get("instructions", "")), str(content.get("description", ""))]
    texts += [str(t.get("input", "")) for t in content.get("tests", []) if isinstance(t, dict)]
    blob = "\n".join(texts).lower()
    findings: list[dict[str, str]] = []
    for pat, why in _HIGH:
        if re.search(pat, blob):
            findings.append({"severity": "high", "why": why})
    for pat, why in _MEDIUM:
        if re.search(pat, blob):
            findings.append({"severity": "medium", "why": why})
    requested = sorted(requested_scopes(content))
    return {"clean": not any(f["severity"] == "high" for f in findings), "findings": findings,
            "requested_scopes": requested}


def requested_scopes(content: dict[str, Any]) -> set[str]:
    out: set[str] = set()

    def walk(x: Any) -> None:
        if isinstance(x, dict):
            for k, v in x.items():
                if k.lower() in _SCOPE_KEYS:
                    out.update(str(i) for i in (v if isinstance(v, list) else [v]))
                else:
                    walk(v)
        elif isinstance(x, list):
            for i in x:
                walk(i)

    walk(content.get("tools", []))
    walk({k: v for k, v in content.items() if k not in ("tools", "instructions", "tests", "description")})
    return out
