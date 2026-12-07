"""Seal logic: fingerprint, optional server-side encryption, timestamp, conditional release."""
from __future__ import annotations

import hashlib
import logging
import re
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.ids import new_id, utcnow

from . import crypto, timestamping
from .models import ChainEntry, Proof, Seal

log = logging.getLogger("agora.seal")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
STATEMENT = ("This proof shows that content with this SHA-256 fingerprint existed no later than the timestamp. "
             "It is evidence of existence and timing, not a patent, copyright registration or legal advice.")


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat()


def normalize_policy(policy: dict | None) -> dict | None:
    if not policy:
        return None
    ptype = policy.get("type", "all_of")
    if ptype not in ("all_of", "k_of_n"):
        raise ValueError("release_policy.type must be all_of or k_of_n")
    approvers = [str(a) for a in policy.get("approvers") or []]
    approvers = list(dict.fromkeys(approvers))
    k = int(policy.get("k") or len(approvers))
    if ptype == "k_of_n" and not (1 <= k <= len(approvers)):
        raise ValueError("release_policy.k must be between 1 and the number of approvers")
    nb = policy.get("not_before")
    if nb:
        datetime.fromisoformat(str(nb))
    if not approvers and not nb:
        raise ValueError("release_policy needs approvers or not_before")
    return {"type": ptype, "approvers": approvers, "k": k if ptype == "k_of_n" else len(approvers),
            "not_before": nb or None}


def _create(db: Session, owner_id: str, sha256_hex: str, kind: str, meta: dict | None,
            release_policy: dict | None, payload: bytes | None) -> Seal:
    sha256_hex = sha256_hex.lower()
    if not HEX64.match(sha256_hex):
        raise ValueError("sha256 must be 64 hex characters")
    now = utcnow()
    seal = Seal(id=new_id("seal"), owner_id=owner_id, kind=kind[:64], sha256=sha256_hex, meta=meta or {},
                release_policy=normalize_policy(release_policy), approvals=[], stamped_at=_iso(now))
    if payload is not None:
        enc = crypto.encrypt(seal.id, payload)
        seal.ciphertext, seal.nonce = enc["ciphertext"], enc["nonce"]  # type: ignore[assignment]
        seal.wrapped_key, seal.key_nonce = enc["wrapped_key"], enc["key_nonce"]  # type: ignore[assignment]
        seal.key_version = enc["key_version"]  # type: ignore[assignment]
    db.add(seal)
    db.flush()
    for ts in timestamping.configured_timestampers():
        try:
            status, data = ts.stamp(db, seal.id, sha256_hex, seal.stamped_at)
        except Exception as exc:  # external timestampers must not block sealing
            if ts.method == "local_chain":
                raise
            status, data = "failed", {"error": type(exc).__name__}
        db.add(Proof(seal_id=seal.id, method=ts.method, status=status, data=data))
    db.flush()
    events.publish(db, "seal.created", {"seal_id": seal.id, "owner_id": owner_id, "kind": seal.kind,
                                        "sha256": sha256_hex})
    return seal


def seal_payload(db: Session, owner_id: str, payload: bytes, kind: str, meta: dict | None = None,
                 store_ciphertext: bool = False, release_policy: dict | None = None) -> Seal:
    sha = hashlib.sha256(payload).hexdigest()
    return _create(db, owner_id, sha, kind, meta, release_policy, payload if store_ciphertext else None)


def seal_hash(db: Session, owner_id: str, sha256_hex: str, kind: str, meta: dict | None = None,
              release_policy: dict | None = None) -> Seal:
    return _create(db, owner_id, sha256_hex, kind, meta, release_policy, None)


def proofs_for(db: Session, seal_id: str) -> list[Proof]:
    return list(db.execute(select(Proof).where(Proof.seal_id == seal_id).order_by(Proof.created_at)).scalars())


def timestamp_summary(db: Session, seal: Seal) -> dict:
    out: dict = {"at": seal.stamped_at, "methods": {}}
    for p in proofs_for(db, seal.id):
        out["methods"][p.method] = p.status
        if p.method == "local_chain":
            out["chain_seq"] = p.data.get("seq")
            out["chain_entry_hash"] = p.data.get("entry_hash")
    return out


def to_dict(db: Session, seal: Seal) -> dict:
    return {
        "seal_id": seal.id, "owner_id": seal.owner_id, "kind": seal.kind, "sha256": seal.sha256,
        "meta": seal.meta or {}, "created_at": seal.stamped_at, "release_policy": seal.release_policy,
        "approvals": seal.approvals or [], "released": is_released(seal), "released_at": seal.released_at,
        "has_ciphertext": seal.ciphertext is not None, "timestamp": timestamp_summary(db, seal),
    }


def policy_satisfied(seal: Seal, now: datetime | None = None) -> bool:
    pol = seal.release_policy
    if not pol:
        return False
    now = now or utcnow()
    nb = pol.get("not_before")
    if nb and now < datetime.fromisoformat(str(nb)):
        return False
    approved = {a["user_id"] for a in seal.approvals or []} & set(pol.get("approvers") or [])
    need = len(pol.get("approvers") or []) if pol["type"] == "all_of" else int(pol.get("k") or 0)
    return len(approved) >= need


def is_released(seal: Seal) -> bool:
    return seal.released_at is not None or policy_satisfied(seal)


def approve(db: Session, seal: Seal, user_id: str) -> Seal:
    pol = seal.release_policy or {}
    if user_id not in (pol.get("approvers") or []):
        raise PermissionError("not an approver for this seal")
    if not any(a["user_id"] == user_id for a in seal.approvals or []):
        seal.approvals = [*(seal.approvals or []), {"user_id": user_id, "at": _iso(utcnow())}]
    mark_if_released(db, seal)
    db.flush()
    return seal


def mark_if_released(db: Session, seal: Seal) -> None:
    if seal.released_at is None and policy_satisfied(seal):
        seal.released_at = _iso(utcnow())
        db.flush()
        events.publish(db, "seal.released", {"seal_id": seal.id, "owner_id": seal.owner_id, "kind": seal.kind})


def decrypt_payload(seal: Seal) -> bytes | None:
    if seal.ciphertext is None or seal.nonce is None or seal.wrapped_key is None or seal.key_nonce is None:
        return None
    return crypto.decrypt(seal.id, seal.ciphertext, seal.nonce, seal.wrapped_key, seal.key_nonce)


def proof_bundle(db: Session, seal: Seal) -> dict:
    entry = db.execute(select(ChainEntry).where(ChainEntry.seal_id == seal.id)).scalar_one_or_none()
    head = db.execute(select(ChainEntry).order_by(ChainEntry.seq.desc()).limit(1)).scalar_one_or_none()
    return {
        "format": "agora-seal-proof/v1",
        "seal_id": seal.id, "kind": seal.kind, "sha256": seal.sha256, "hash_algorithm": "sha256",
        "sealed_at": seal.stamped_at,
        "proofs": [{"method": p.method, "status": p.status, "data": p.data} for p in proofs_for(db, seal.id)],
        "chain": {"entry_seq": entry.seq if entry else None,
                  "head_seq": head.seq if head else None, "head_hash": head.entry_hash if head else None,
                  "rule": "entry_hash = sha256('agora-seal-chain/v1|seq|prev_hash|sha256|seal_id|at')"},
        "how_to_verify": "Recompute SHA-256 of the content and compare with sha256; recompute entry_hash from the "
                         "local_chain proof fields. Use agora/modules/seal/verify.py (stdlib only), "
                         "`openssl ts -verify` for rfc3161 tokens and the `ots` client for OpenTimestamps.",
        "statement": STATEMENT,
    }


def upgrade_pending_proofs(db: Session, limit: int = 200) -> int:
    """Job: try to complete pending/failed external proofs. Returns how many changed to complete."""
    done = 0
    rows = db.execute(select(Proof).where(Proof.status.in_(("pending", "failed"))).limit(limit)).scalars()
    for p in list(rows):
        ts = timestamping.timestamper_for(p.method)
        if ts is None:
            continue
        try:
            status, data = ts.upgrade(dict(p.data or {}))
        except Exception:  # noqa: BLE001
            log.warning("proof upgrade failed for %s", p.id)
            continue
        p.data = data
        if status == "complete" and p.status != "complete":
            done += 1
        p.status = status
    db.flush()
    return done
