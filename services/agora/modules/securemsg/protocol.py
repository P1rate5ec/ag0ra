"""Reference CLIENT implementation of Agora secure messaging, suite `agora-e2e/v1`.

This code runs on member devices (web, mobile, CLI). The server never calls any function here that needs a
private key; it only uses `verify_bundle` to reject malformed key bundles. Tests use this module to act as
clients. The byte-exact specification is in README.md ("Protocol"); web/src/lib/securemsg must match it.

No new primitives are defined here. Everything comes from pyca/cryptography (OpenSSL):
- KEM: X-Wing (draft-connolly-cfrg-xwing-kem), the hybrid of ML-KEM-768 (FIPS 203) and X25519. Only the
  combiner (one SHA3-256 call, as written in the draft) is assembled here.
- Signatures: Ed25519 AND ML-DSA-65 (FIPS 204). Both must verify.
- HKDF-SHA256, AES-256-GCM.

Rule: every failure rejects and delivers nothing.

Off by default: the server accepts this suite only when AGORA_SECUREMSG_PQ=1. OpenPGP is the default mode.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import struct
from dataclasses import dataclass, field

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA65PrivateKey, MLDSA65PublicKey
from cryptography.hazmat.primitives.asymmetric.mlkem import MLKEM768PrivateKey, MLKEM768PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

SUITE = "agora-e2e/v1"
XWING_LABEL = b"\\.//^\\"  # 0x5c2e2f2f5e5c, from the X-Wing draft
MLKEM_PK, MLKEM_CT, X_LEN = 1184, 1088, 32
XWING_PK, XWING_CT = MLKEM_PK + X_LEN, MLKEM_CT + X_LEN
MLDSA_PK = 1952
PAD_BUCKETS = (256, 1024, 4096, 16384, 65536, 262144)
MAX_BODY = PAD_BUCKETS[-1] - 4


class E2EError(Exception):
    """Any failure. The receiver shows nothing from the message."""


def b64e(b: bytes) -> str:
    return base64.b64encode(b).decode()


def b64d(s: str) -> bytes:
    try:
        return base64.b64decode(s, validate=True)
    except Exception as exc:
        raise E2EError("bad base64") from exc


def canonical(obj: object) -> bytes:
    """JSON with sorted keys, no spaces, UTF-8. Both sides must produce identical bytes."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


# ---------------------------------------------------------------- X-Wing (KEM)

def _xwing_expand(seed: bytes) -> tuple[MLKEM768PrivateKey, X25519PrivateKey]:
    if len(seed) != 32:
        raise E2EError("x-wing seed must be 32 bytes")
    expanded = hashlib.shake_256(seed).digest(96)
    return MLKEM768PrivateKey.from_seed_bytes(expanded[:64]), X25519PrivateKey.from_private_bytes(expanded[64:])


def xwing_public_key(seed: bytes) -> bytes:
    m, x = _xwing_expand(seed)
    return m.public_key().public_bytes_raw() + x.public_key().public_bytes_raw()


def _combine(ss_m: bytes, ss_x: bytes, ct_x: bytes, pk_x: bytes) -> bytes:
    return hashlib.sha3_256(ss_m + ss_x + ct_x + pk_x + XWING_LABEL).digest()


def xwing_encapsulate(pk: bytes) -> tuple[bytes, bytes]:
    """Returns (shared_secret 32 bytes, ciphertext 1120 bytes)."""
    if len(pk) != XWING_PK:
        raise E2EError("bad x-wing public key length")
    try:
        pk_m, pk_x = pk[:MLKEM_PK], pk[MLKEM_PK:]
        ss_m, ct_m = MLKEM768PublicKey.from_public_bytes(pk_m).encapsulate()
        eph = X25519PrivateKey.generate()
        ct_x = eph.public_key().public_bytes_raw()
        ss_x = eph.exchange(X25519PublicKey.from_public_bytes(pk_x))
    except E2EError:
        raise
    except Exception as exc:
        raise E2EError("encapsulation failed") from exc
    return _combine(ss_m, ss_x, ct_x, pk_x), ct_m + ct_x


def xwing_decapsulate(seed: bytes, ct: bytes) -> bytes:
    if len(ct) != XWING_CT:
        raise E2EError("bad x-wing ciphertext length")
    m, x = _xwing_expand(seed)
    try:
        ss_m = m.decapsulate(ct[:MLKEM_CT])
        ct_x = ct[MLKEM_CT:]
        ss_x = x.exchange(X25519PublicKey.from_public_bytes(ct_x))
    except Exception as exc:
        raise E2EError("decapsulation failed") from exc
    return _combine(ss_m, ss_x, ct_x, x.public_key().public_bytes_raw())


# ---------------------------------------------------------------- hybrid signatures

def _prekey_msg(prekey_id: str, pk: bytes) -> bytes:
    return b"agora-e2e/v1|prekey|" + prekey_id.encode() + b"|" + pk


def hybrid_verify(ik_ed: str, ik_pq: str, msg: bytes, sig: dict) -> bool:
    try:
        Ed25519PublicKey.from_public_bytes(b64d(ik_ed)).verify(b64d(sig["ed25519"]), msg)
        MLDSA65PublicKey.from_public_bytes(b64d(ik_pq)).verify(b64d(sig["mldsa65"]), msg)
        return True
    except Exception:  # noqa: BLE001
        return False


def verify_bundle(bundle: dict) -> bool:
    """Public check of a device bundle (the server runs this too). True only if well formed and signed."""
    try:
        if bundle.get("suite") != SUITE:
            return False
        ed, pq, pre = bundle["ik_ed25519"], bundle["ik_mldsa65"], bundle["prekey"]
        if len(b64d(ed)) != 32 or len(b64d(pq)) != MLDSA_PK:
            return False
        pk = b64d(pre["pk"])
        if len(pk) != XWING_PK or not (1 <= len(pre["id"]) <= 64):
            return False
        return hybrid_verify(ed, pq, _prekey_msg(pre["id"], pk), pre["sig"])
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------- device state (client side)

@dataclass
class Device:
    """A member's device. Private material stays on the device (IndexedDB / Keychain / Keystore)."""

    user_id: str
    ed: Ed25519PrivateKey = field(default_factory=Ed25519PrivateKey.generate)
    pq_seed: bytes = field(default_factory=lambda: os.urandom(32))
    prekeys: dict[str, bytes] = field(default_factory=dict)  # prekey id -> X-Wing seed (keep a few, then erase)
    current_prekey: str = ""
    device_id: str = ""  # assigned by the server on registration

    def __post_init__(self) -> None:
        if not self.prekeys:
            self.rotate_prekey()

    @property
    def pq(self) -> MLDSA65PrivateKey:
        return MLDSA65PrivateKey.from_seed_bytes(self.pq_seed)

    def sign(self, msg: bytes) -> dict:
        return {"ed25519": b64e(self.ed.sign(msg)), "mldsa65": b64e(self.pq.sign(msg))}

    def rotate_prekey(self, keep: int = 3) -> None:
        """New signed prekey. Older seeds beyond `keep` are erased (bounds the forward-secrecy window)."""
        pid = base64.urlsafe_b64encode(os.urandom(12)).decode()
        self.prekeys[pid] = os.urandom(32)
        self.current_prekey = pid
        for old in list(self.prekeys)[:-keep]:
            del self.prekeys[old]

    def export_state(self) -> dict:
        """Private state in the same JSON shape as the web client's DeviceState. Store it encrypted, on device only."""
        return {"user_id": self.user_id, "device_id": self.device_id, "ed_seed": b64e(self.ed.private_bytes_raw()),
                "pq_seed": b64e(self.pq_seed), "prekeys": {k: b64e(v) for k, v in self.prekeys.items()},
                "current_prekey": self.current_prekey}

    @classmethod
    def from_state(cls, st: dict) -> Device:
        return cls(user_id=st["user_id"], device_id=st["device_id"],
                   ed=Ed25519PrivateKey.from_private_bytes(b64d(st["ed_seed"])), pq_seed=b64d(st["pq_seed"]),
                   prekeys={k: b64d(v) for k, v in st["prekeys"].items()}, current_prekey=st["current_prekey"])

    def bundle(self) -> dict:
        pid = self.current_prekey
        pk = xwing_public_key(self.prekeys[pid])
        return {
            "suite": SUITE,
            "ik_ed25519": b64e(self.ed.public_key().public_bytes_raw()),
            "ik_mldsa65": b64e(self.pq.public_key().public_bytes_raw()),
            "prekey": {"id": pid, "pk": b64e(pk), "sig": self.sign(_prekey_msg(pid, pk))},
        }


# ---------------------------------------------------------------- padding

def pad(data: bytes) -> bytes:
    if len(data) > MAX_BODY:
        raise E2EError("message too large")
    size = next(b for b in PAD_BUCKETS if b >= len(data) + 4)
    return struct.pack(">I", len(data)) + data + b"\x00" * (size - 4 - len(data))


def unpad(data: bytes) -> bytes:
    if len(data) < 4 or len(data) not in PAD_BUCKETS:
        raise E2EError("bad padding")
    (n,) = struct.unpack(">I", data[:4])
    if n > len(data) - 4 or any(data[4 + n:]):
        raise E2EError("bad padding")
    return data[4:4 + n]


# ---------------------------------------------------------------- messages

def _wrap_info(device_id: str, prekey_id: str) -> bytes:
    return b"agora-e2e/v1|wrap|" + device_id.encode() + b"|" + prekey_id.encode()


def _sig_msg(aad: bytes, inner_unsigned: dict) -> bytes:
    return b"agora-e2e/v1|msg|" + hashlib.sha256(aad).digest() + hashlib.sha256(canonical(inner_unsigned)).digest()


def encrypt_message(sender: Device, conv_id: str, body: str, recipients: dict[str, dict], sent: int) -> dict:
    """Encrypt `body` once and wrap its key to every recipient device.

    `recipients` maps device_id -> that device's public bundle (as fetched from the server, already checked
    against the member's verified safety number where possible). Include the sender's own other devices.
    Returns the JSON the client posts to `POST /v1/securemsg/messages`.
    """
    header = {"v": 1, "suite": SUITE, "conv": conv_id, "msg": base64.urlsafe_b64encode(os.urandom(16)).decode()}
    aad = canonical(header)
    inner = {"from_user": sender.user_id, "from_device": sender.device_id, "sent": int(sent), "body": body,
             "recipients": sorted(recipients)}
    inner["sig"] = sender.sign(_sig_msg(aad, inner))
    k, nonce = AESGCM.generate_key(256), os.urandom(12)
    ct = AESGCM(k).encrypt(nonce, pad(canonical(inner)), aad)
    deliveries = []
    for device_id, bundle in sorted(recipients.items()):
        if not verify_bundle(bundle):
            raise E2EError("recipient bundle failed verification")
        pre = bundle["prekey"]
        ss, kem_ct = xwing_encapsulate(b64d(pre["pk"]))
        kek = HKDF(hashes.SHA256(), 32, hashlib.sha256(aad).digest(), _wrap_info(device_id, pre["id"])).derive(ss)
        wn = os.urandom(12)
        deliveries.append({"device_id": device_id, "wrapped_key": {
            "prekey": pre["id"], "kem_ct": b64e(kem_ct), "nonce": b64e(wn), "ct": b64e(AESGCM(kek).encrypt(wn, k, aad))}})
    return {"mode": SUITE, "header": header, "nonce": b64e(nonce), "ciphertext": b64e(ct), "deliveries": deliveries}


def decrypt_message(me: Device, delivery: dict, sender_bundles: dict[str, dict]) -> dict:
    """Open one inbox item. `sender_bundles` maps device_id -> bundle for devices of the claimed sender
    (fetched from the server; compare against the verified safety number). Returns the inner payload."""
    try:
        header = delivery["header"]
        if header.get("v") != 1 or header.get("suite") != SUITE:
            raise E2EError("unknown suite")
        aad = canonical(header)
        w = delivery["wrapped_key"]
        seed = me.prekeys.get(w["prekey"])
        if seed is None:
            raise E2EError("prekey not held (erased or never existed)")
        ss = xwing_decapsulate(seed, b64d(w["kem_ct"]))
        kek = HKDF(hashes.SHA256(), 32, hashlib.sha256(aad).digest(), _wrap_info(me.device_id, w["prekey"])).derive(ss)
        k = AESGCM(kek).decrypt(b64d(w["nonce"]), b64d(w["ct"]), aad)
        inner = json.loads(unpad(AESGCM(k).decrypt(b64d(delivery["nonce"]), b64d(delivery["ciphertext"]), aad)))
        sig = inner.pop("sig")
        sb = sender_bundles.get(inner["from_device"])
        if sb is None or not hybrid_verify(sb["ik_ed25519"], sb["ik_mldsa65"], _sig_msg(aad, inner), sig):
            raise E2EError("bad signature")
        if me.device_id not in inner["recipients"]:
            raise E2EError("not addressed to this device")
        return inner
    except E2EError:
        raise
    except Exception as exc:
        raise E2EError("message rejected") from exc


# ---------------------------------------------------------------- safety numbers

def fingerprint(user_id: str, bundles: list[dict]) -> bytes:
    keys = sorted(b64d(b["ik_ed25519"]) + b64d(b["ik_mldsa65"]) for b in bundles)
    h = b"agora-e2e/v1|fp|" + user_id.encode()
    for k in keys:
        h = hashlib.sha512(h + k).digest()
    return hashlib.sha512(h).digest()[:30]


def safety_number(user_a: str, bundles_a: list[dict], user_b: str, bundles_b: list[dict]) -> str:
    """60 digits, the same on both sides. Compare in person or by QR."""
    fps = sorted([fingerprint(user_a, bundles_a), fingerprint(user_b, bundles_b)])
    digits = []
    for fp in fps:
        for i in range(0, 30, 5):
            digits.append(f"{int.from_bytes(fp[i:i + 5], 'big') % 100000:05d}")
    return " ".join(digits)
