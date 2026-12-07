"""Encryption at rest for Outside Ear text (Fernet: AES-128-CBC + HMAC-SHA256).

Key: `AGORA_OUTSIDEEAR_KEY` (a Fernet key). Without it a key is derived from the app's internal secret: fine for dev and
tests, NOT for production (listed in docs/NEEDS_HUMAN.md: use a KMS-held key and rotate with MultiFernet).
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
from typing import Any

from cryptography.fernet import Fernet


def _fernet() -> Fernet:
    key = os.environ.get("AGORA_OUTSIDEEAR_KEY")
    if not key:
        from agora.core.config import get_settings

        seed = ("outsideear:" + get_settings().internal_webhook_secret).encode()
        key = base64.urlsafe_b64encode(hashlib.sha256(seed).digest()).decode()
    return Fernet(key.encode() if isinstance(key, str) else key)


def enc(text: str) -> str:
    return _fernet().encrypt(text.encode()).decode()


def dec(token: str) -> str:
    return _fernet().decrypt(token.encode()).decode()


def enc_json(obj: Any) -> str:
    return enc(json.dumps(obj))


def dec_json(token: str) -> Any:
    return json.loads(dec(token))
