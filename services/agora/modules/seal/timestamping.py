"""Timestampers: local hash chain (always on), RFC 3161 TSA and OpenTimestamps (off by default).

External timestampers talk through an injectable `Transport` so that tests never touch the network.
Enable them with env vars:
- AGORA_SEAL_TSA_URL: an RFC 3161 TSA endpoint (for example https://freetsa.org/tsr).
- AGORA_SEAL_OTS_CALENDARS: comma-separated OpenTimestamps calendar URLs.
- AGORA_SEAL_TIMESTAMP_NETWORK=true: lets the server reach them (the real httpx transport). Off by default, so dev
  and tests never touch the network; an explicit `set_transport(...)` always wins.
"""
from __future__ import annotations

import base64
import hashlib
import os
import secrets
from collections.abc import Callable
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import ChainEntry

CHAIN_DOMAIN = "agora-seal-chain/v1"
GENESIS = "0" * 64

# transport(method, url, body, headers) -> response bytes. Raises on failure.
Transport = Callable[[str, str, bytes | None, dict[str, str]], bytes]


def _no_network(method: str, url: str, body: bytes | None, headers: dict[str, str]) -> bytes:
    raise RuntimeError("no transport configured for external timestamping")


_injected: Transport | None = None


def set_transport(transport: Transport | None) -> None:
    """Inject an HTTP transport (a fake in tests). None returns to the settings-chosen transport."""
    global _injected
    _injected = transport


def _transport(method: str, url: str, body: bytes | None, headers: dict[str, str]) -> bytes:
    if _injected is not None:
        return _injected(method, url, body, headers)
    from agora.core.config import get_settings

    send = http_transport if get_settings().seal_timestamp_network else _no_network
    return send(method, url, body, headers)


def http_transport(method: str, url: str, body: bytes | None, headers: dict[str, str]) -> bytes:
    """Real transport using httpx. Never used in tests."""
    import httpx

    resp = httpx.request(method, url, content=body, headers=headers, timeout=20)
    resp.raise_for_status()
    return resp.content


def chain_entry_hash(seq: int, prev_hash: str, sha256_hex: str, seal_id: str, at: str) -> str:
    msg = f"{CHAIN_DOMAIN}|{seq}|{prev_hash}|{sha256_hex}|{seal_id}|{at}"
    return hashlib.sha256(msg.encode()).hexdigest()


class Timestamper(Protocol):
    method: str

    def stamp(self, db: Session, seal_id: str, sha256_hex: str, at: str) -> tuple[str, dict]:
        """Return (status, proof data)."""
        ...

    def upgrade(self, data: dict) -> tuple[str, dict]:
        """Try to complete a pending proof. Return (status, data)."""
        ...


class LocalChainTimestamper:
    method = "local_chain"

    def stamp(self, db: Session, seal_id: str, sha256_hex: str, at: str) -> tuple[str, dict]:
        last = db.execute(select(ChainEntry).order_by(ChainEntry.seq.desc()).limit(1)).scalar_one_or_none()
        seq = (last.seq + 1) if last else 1
        prev = last.entry_hash if last else GENESIS
        entry_hash = chain_entry_hash(seq, prev, sha256_hex, seal_id, at)
        db.add(ChainEntry(seq=seq, seal_id=seal_id, sha256=sha256_hex, prev_hash=prev, at=at, entry_hash=entry_hash))
        db.flush()
        return "complete", {"seq": seq, "prev_hash": prev, "sha256": sha256_hex, "seal_id": seal_id, "at": at,
                            "entry_hash": entry_hash, "domain": CHAIN_DOMAIN}

    def upgrade(self, data: dict) -> tuple[str, dict]:
        return "complete", data


def verify_chain(db: Session) -> dict:
    """Walk the whole chain and check every link. Returns {"ok", "length", "head", "broken_at"}."""
    prev = GENESIS
    n = 0
    for e in db.execute(select(ChainEntry).order_by(ChainEntry.seq)).scalars():
        n += 1
        if e.seq != n or e.prev_hash != prev or chain_entry_hash(e.seq, e.prev_hash, e.sha256, e.seal_id, e.at) != e.entry_hash:
            return {"ok": False, "length": n, "head": prev, "broken_at": e.seq}
        prev = e.entry_hash
    return {"ok": True, "length": n, "head": prev, "broken_at": None}


# --- RFC 3161 -----------------------------------------------------------------------------------

def _der_len(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def _tlv(tag: int, value: bytes) -> bytes:
    return bytes([tag]) + _der_len(len(value)) + value


def _der_int(n: int) -> bytes:
    b = n.to_bytes((n.bit_length() + 8) // 8 or 1, "big")
    return _tlv(0x02, b)


SHA256_OID = bytes.fromhex("0609608648016503040201")  # 2.16.840.1.101.3.4.2.1


def build_tsq(sha256_hex: str, nonce: int) -> bytes:
    """DER TimeStampReq: version 1, messageImprint (sha256), nonce, certReq TRUE."""
    alg = _tlv(0x30, SHA256_OID + b"\x05\x00")
    imprint = _tlv(0x30, alg + _tlv(0x04, bytes.fromhex(sha256_hex)))
    return _tlv(0x30, _der_int(1) + imprint + _der_int(nonce) + _tlv(0x01, b"\xff"))


class RFC3161Timestamper:
    """Sends a TimeStampReq; stores the DER TimeStampResp. Verify offline with `openssl ts -verify`."""

    method = "rfc3161"

    def __init__(self, url: str):
        self.url = url

    def stamp(self, db: Session, seal_id: str, sha256_hex: str, at: str) -> tuple[str, dict]:
        nonce = secrets.randbits(63)
        tsq = build_tsq(sha256_hex, nonce)
        data = {"tsa_url": self.url, "nonce": nonce, "tsq_b64": base64.b64encode(tsq).decode()}
        try:
            tsr = _transport("POST", self.url, tsq, {"Content-Type": "application/timestamp-query"})
        except Exception as exc:  # noqa: BLE001
            return "pending", {**data, "error": type(exc).__name__}
        return "complete", {**data, "tsr_b64": base64.b64encode(tsr).decode()}

    def upgrade(self, data: dict) -> tuple[str, dict]:
        if data.get("tsr_b64"):
            return "complete", data
        try:
            tsr = _transport("POST", data["tsa_url"], base64.b64decode(data["tsq_b64"]),
                             {"Content-Type": "application/timestamp-query"})
        except Exception as exc:  # noqa: BLE001
            return "pending", {**data, "error": type(exc).__name__}
        data = {k: v for k, v in data.items() if k != "error"}
        return "complete", {**data, "tsr_b64": base64.b64encode(tsr).decode()}


# --- OpenTimestamps -----------------------------------------------------------------------------

class OpenTimestampsTimestamper:
    """Submits the digest to OTS calendars. The calendar answer is a pending attestation; once the
    calendar has anchored it in Bitcoin (hours), `upgrade` fetches the completed timestamp.
    Verify offline with the `ots` client after rebuilding a .ots file from the stored bytes."""

    method = "opentimestamps"

    def __init__(self, calendars: list[str]):
        self.calendars = [c.rstrip("/") for c in calendars]

    def stamp(self, db: Session, seal_id: str, sha256_hex: str, at: str) -> tuple[str, dict]:
        results: dict[str, str] = {}
        for cal in self.calendars:
            try:
                resp = _transport("POST", f"{cal}/digest", bytes.fromhex(sha256_hex),
                                  {"Accept": "application/vnd.opentimestamps.v1"})
                results[cal] = base64.b64encode(resp).decode()
            except Exception:  # noqa: BLE001, S112 - one calendar down must not block the others
                continue
        return "pending", {"digest": sha256_hex, "calendar_responses_b64": results, "upgraded_b64": {}}

    def upgrade(self, data: dict) -> tuple[str, dict]:
        upgraded = dict(data.get("upgraded_b64") or {})
        for cal in self.calendars or list((data.get("calendar_responses_b64") or {}).keys()):
            if cal in upgraded:
                continue
            try:
                resp = _transport("GET", f"{cal}/timestamp/{data['digest']}", None,
                                  {"Accept": "application/vnd.opentimestamps.v1"})
                upgraded[cal] = base64.b64encode(resp).decode()
            except Exception:  # noqa: BLE001, S112 - one calendar down must not block the others
                continue
        data = {**data, "upgraded_b64": upgraded}
        return ("complete" if upgraded else "pending"), data


def configured_timestampers() -> list[Timestamper]:
    """Local chain always; external ones only when their env var is set."""
    out: list[Timestamper] = [LocalChainTimestamper()]
    tsa = os.environ.get("AGORA_SEAL_TSA_URL", "").strip()
    if tsa:
        out.append(RFC3161Timestamper(tsa))
    cals = [c.strip() for c in os.environ.get("AGORA_SEAL_OTS_CALENDARS", "").split(",") if c.strip()]
    if cals:
        out.append(OpenTimestampsTimestamper(cals))
    return out


def timestamper_for(method: str) -> Timestamper | None:
    if method == "local_chain":
        return LocalChainTimestamper()
    if method == "rfc3161":
        return RFC3161Timestamper(os.environ.get("AGORA_SEAL_TSA_URL", ""))
    if method == "opentimestamps":
        cals = [c.strip() for c in os.environ.get("AGORA_SEAL_OTS_CALENDARS", "").split(",") if c.strip()]
        return OpenTimestampsTimestamper(cals)
    return None
