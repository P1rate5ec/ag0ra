"""Secure messaging logic: device key directory and a sealed mailbox. The server cannot read any message."""
from __future__ import annotations

import base64
import os
from datetime import timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.groups import groups_of
from agora.core.ids import utcnow
from agora.core.notify import notify

from . import protocol
from .models import SecuremsgDelivery, SecuremsgDevice, SecuremsgMessage

SUITES = (protocol.SUITE, "openpgp")
DEFAULT_SUITE = "openpgp"
MAX_DEVICES = 10
MAX_DELIVERIES = 100
MAX_CIPHERTEXT = 360_000  # base64 of the largest pad bucket (262144 bytes) plus GCM tag, with slack
MAX_PGP_KEY = 64_000


def retention_days() -> int:
    return max(1, min(30, int(os.environ.get("AGORA_SECUREMSG_RETENTION_DAYS", "14"))))


def pq_enabled() -> bool:
    """The built-in post-quantum suite is off unless AGORA_SECUREMSG_PQ=1 (the founder, 2026-12-06: PGP for now)."""
    return os.environ.get("AGORA_SECUREMSG_PQ", "0") == "1"


def enabled_suites() -> tuple[str, ...]:
    return SUITES if pq_enabled() else (DEFAULT_SUITE,)


class Rejected(ValueError):
    pass


# ---------------------------------------------------------------- who may talk to whom

def _is_connected(db: Session, a: str, b: str) -> bool:
    try:
        from agora.modules.requests import api as requests_api
    except Exception:  # noqa: BLE001 - module missing: fail closed
        return False
    return bool(requests_api.are_connected(db, a, b))


def _is_blocked(db: Session, a: str, b: str) -> bool:
    try:
        from agora.modules.moderation import api as moderation_api
    except Exception:  # noqa: BLE001 - module missing: fail closed
        return True
    return bool(moderation_api.is_blocked(db, a, b))


def _share_group(db: Session, a: str, b: str) -> bool:
    ga = {g.id for g in groups_of(db, a)}
    return bool(ga) and any(g.id in ga for g in groups_of(db, b))


def may_contact(db: Session, sender: str, recipient: str) -> bool:
    """Self, or connected / in a shared group, and no block either way."""
    if sender == recipient:
        return True
    if _is_blocked(db, sender, recipient):
        return False
    return _is_connected(db, sender, recipient) or _share_group(db, sender, recipient)


# ---------------------------------------------------------------- devices

def _valid_pgp_public_key(armored: str) -> bool:
    a = armored.strip()
    return (len(a) <= MAX_PGP_KEY and a.startswith("-----BEGIN PGP PUBLIC KEY BLOCK-----")
            and a.endswith("-----END PGP PUBLIC KEY BLOCK-----") and "PRIVATE KEY" not in a)


def register_device(db: Session, user_id: str, suite: str, bundle: dict | None, openpgp_key: str | None
                    ) -> SecuremsgDevice:
    if suite not in SUITES:
        raise Rejected("unknown suite")
    if suite not in enabled_suites():
        raise Rejected(f"suite {suite} is not enabled on this server; use openpgp")
    if openpgp_key and "PRIVATE KEY" in openpgp_key:
        raise Rejected("that is a PRIVATE key. Never paste it anywhere; upload only your public key")
    if suite == protocol.SUITE and not (bundle and protocol.verify_bundle(bundle)):
        raise Rejected("bundle is malformed or its signatures do not verify")
    if suite == "openpgp" and not (openpgp_key and _valid_pgp_public_key(openpgp_key)):
        raise Rejected("openpgp_key must be one ASCII-armoured PGP PUBLIC KEY BLOCK")
    active = db.scalar(select(func.count()).select_from(SecuremsgDevice).where(
        SecuremsgDevice.user_id == user_id, SecuremsgDevice.revoked_at.is_(None))) or 0
    if active >= MAX_DEVICES:
        raise Rejected(f"at most {MAX_DEVICES} active devices; revoke one first")
    dev = SecuremsgDevice(user_id=user_id, suite=suite, bundle=bundle if suite == protocol.SUITE else None,
                          openpgp_key=openpgp_key.strip() if suite == "openpgp" and openpgp_key else None)
    db.add(dev)
    db.flush()
    # Account-takeover tripwire: a stolen session adding its own device is the classic way to read E2E mail.
    notify(db, user_id, "securemsg.new_device", "A new device can now read your secure messages",
           "If this was not you, revoke it in Settings > Secure messages and sign out everywhere.",
           {"device_id": dev.id})
    events.publish(db, "securemsg.device_changed", {"user_id": user_id})
    return dev


def own_device(db: Session, user_id: str, device_id: str) -> SecuremsgDevice:
    dev = db.get(SecuremsgDevice, device_id)
    if dev is None or dev.user_id != user_id or dev.revoked_at is not None:
        raise LookupError("device not found")
    return dev


def rotate_prekey(db: Session, user_id: str, device_id: str, bundle: dict) -> SecuremsgDevice:
    dev = own_device(db, user_id, device_id)
    if dev.suite != protocol.SUITE or not protocol.verify_bundle(bundle):
        raise Rejected("bundle is malformed or its signatures do not verify")
    old = dev.bundle or {}
    if (bundle["ik_ed25519"], bundle["ik_mldsa65"]) != (old.get("ik_ed25519"), old.get("ik_mldsa65")):
        raise Rejected("identity keys cannot change; register a new device instead")
    dev.bundle = bundle
    db.flush()
    return dev


def revoke_device(db: Session, user_id: str, device_id: str) -> None:
    dev = own_device(db, user_id, device_id)
    dev.revoked_at = utcnow()
    ids = select(SecuremsgDelivery.id).where(SecuremsgDelivery.recipient_device_id == dev.id)
    db.execute(delete(SecuremsgDelivery).where(SecuremsgDelivery.id.in_(ids)))
    db.flush()
    events.publish(db, "securemsg.device_changed", {"user_id": user_id})


def active_devices(db: Session, user_id: str) -> list[SecuremsgDevice]:
    return list(db.scalars(select(SecuremsgDevice).where(
        SecuremsgDevice.user_id == user_id, SecuremsgDevice.revoked_at.is_(None)).order_by(SecuremsgDevice.created_at)))


def public_view(dev: SecuremsgDevice) -> dict:
    return {"device_id": dev.id, "suite": dev.suite, "bundle": dev.bundle, "openpgp_key": dev.openpgp_key}


def bundles_for(db: Session, viewer: str, user_ids: list[str]) -> dict[str, list[dict]]:
    """Users the viewer may not contact are left out silently, so this is not a membership oracle."""
    out: dict[str, list[dict]] = {}
    for uid in dict.fromkeys(user_ids):
        if may_contact(db, viewer, uid):
            devs = active_devices(db, uid)
            if devs:
                out[uid] = [public_view(d) for d in devs]
    return out


# ---------------------------------------------------------------- mailbox

def _check_wrapped(w: object) -> None:
    if not isinstance(w, dict) or set(w) != {"prekey", "kem_ct", "nonce", "ct"}:
        raise Rejected("wrapped_key must have exactly prekey, kem_ct, nonce, ct")
    if not all(isinstance(v, str) and len(v) <= 2048 for v in w.values()):
        raise Rejected("wrapped_key fields must be short strings")


def send(db: Session, sender: str, mode: str, header: dict, nonce: str, ciphertext: str,
         deliveries: list[dict], expires_in_seconds: int | None = None) -> SecuremsgMessage:
    if mode not in enabled_suites():
        raise Rejected("unknown or disabled mode")
    if set(header) != {"v", "suite", "conv", "msg"} or header.get("suite") != mode:
        raise Rejected("header must be exactly {v, suite, conv, msg} with suite equal to mode")
    conv = header.get("conv")
    if not isinstance(conv, str) or not (8 <= len(conv) <= 64) or not isinstance(header.get("msg"), str):
        raise Rejected("bad conv or msg id")
    if len(ciphertext) > MAX_CIPHERTEXT or not deliveries or len(deliveries) > MAX_DELIVERIES:
        raise Rejected("message too large or bad recipient count")
    if mode == "openpgp" and not ciphertext.strip().startswith("-----BEGIN PGP MESSAGE-----"):
        raise Rejected("openpgp ciphertext must be an ASCII-armoured PGP MESSAGE")
    max_s = retention_days() * 86400
    ttl = max_s if expires_in_seconds is None else max(60, min(max_s, int(expires_in_seconds)))
    expires = utcnow() + timedelta(seconds=ttl)
    rows: list[tuple[SecuremsgDevice, dict | None]] = []
    seen: set[str] = set()
    for d in deliveries:
        dev = db.get(SecuremsgDevice, str(d.get("device_id", "")))
        if dev is None or dev.revoked_at is not None or dev.id in seen or not may_contact(db, sender, dev.user_id):
            raise Rejected("unknown recipient device")  # same answer for "exists but not allowed"
        if dev.suite != mode:
            raise Rejected("recipient device uses another suite")
        w = d.get("wrapped_key")
        if mode == protocol.SUITE:
            _check_wrapped(w)
        seen.add(dev.id)
        rows.append((dev, w if mode == protocol.SUITE else None))
    msg = SecuremsgMessage(conv_id=conv, sender_user_id=sender, mode=mode, header=header, nonce=nonce[:32],
                           ciphertext=ciphertext, expires_at=expires)
    db.add(msg)
    db.flush()
    for dev, w in rows:
        db.add(SecuremsgDelivery(message_id=msg.id, recipient_user_id=dev.user_id, recipient_device_id=dev.id,
                                 wrapped_key=w, expires_at=expires))
    db.flush()
    others = {dev.user_id for dev, _ in rows} - {sender}
    for uid in others:  # content-free push: no sender, no preview
        notify(db, uid, "securemsg.new", "New secure message", "", {})
    return msg


def inbox(db: Session, user_id: str, device_id: str, limit: int = 100) -> list[dict]:
    own_device(db, user_id, device_id)
    now = utcnow()
    rows = db.execute(select(SecuremsgDelivery, SecuremsgMessage).join(
        SecuremsgMessage, SecuremsgMessage.id == SecuremsgDelivery.message_id).where(
        SecuremsgDelivery.recipient_device_id == device_id, SecuremsgDelivery.recipient_user_id == user_id,
        SecuremsgDelivery.expires_at > now).order_by(SecuremsgMessage.created_at).limit(min(limit, 200))).all()
    return [{"delivery_id": d.id, "sender_user_id": m.sender_user_id, "mode": m.mode, "header": m.header,
             "nonce": m.nonce, "ciphertext": m.ciphertext, "wrapped_key": d.wrapped_key,
             "expires_at": d.expires_at.isoformat()} for d, m in rows]


def ack(db: Session, user_id: str, device_id: str, delivery_ids: list[str]) -> int:
    """Delete delivered items. A message row goes when its last delivery is gone."""
    own_device(db, user_id, device_id)
    rows = list(db.scalars(select(SecuremsgDelivery).where(
        SecuremsgDelivery.id.in_(delivery_ids[:500]), SecuremsgDelivery.recipient_device_id == device_id,
        SecuremsgDelivery.recipient_user_id == user_id)))
    msg_ids = {r.message_id for r in rows}
    for r in rows:
        db.delete(r)
    db.flush()
    _drop_orphans(db, msg_ids)
    return len(rows)


def _drop_orphans(db: Session, msg_ids: set[str]) -> None:
    for mid in msg_ids:
        left = db.scalar(select(func.count()).select_from(SecuremsgDelivery).where(SecuremsgDelivery.message_id == mid))
        if not left:
            db.execute(delete(SecuremsgMessage).where(SecuremsgMessage.id == mid))
    db.flush()


def purge_expired(db: Session) -> int:
    now = utcnow()
    n = db.execute(delete(SecuremsgDelivery).where(SecuremsgDelivery.expires_at <= now)).rowcount or 0
    db.execute(delete(SecuremsgMessage).where(SecuremsgMessage.expires_at <= now))
    db.flush()
    return n


def erase_user(db: Session, user_id: str) -> None:
    devs = list(db.scalars(select(SecuremsgDevice).where(SecuremsgDevice.user_id == user_id)))
    touched = set(db.scalars(select(SecuremsgDelivery.message_id).where(SecuremsgDelivery.recipient_user_id == user_id)))
    db.execute(delete(SecuremsgDelivery).where(SecuremsgDelivery.recipient_user_id == user_id))
    msgs = select(SecuremsgMessage.id).where(SecuremsgMessage.sender_user_id == user_id)
    db.execute(delete(SecuremsgDelivery).where(SecuremsgDelivery.message_id.in_(msgs)))
    db.execute(delete(SecuremsgMessage).where(SecuremsgMessage.sender_user_id == user_id))
    for d in devs:
        db.delete(d)
    db.flush()
    _drop_orphans(db, touched)


def new_conv_id() -> str:
    return base64.urlsafe_b64encode(os.urandom(18)).decode()
