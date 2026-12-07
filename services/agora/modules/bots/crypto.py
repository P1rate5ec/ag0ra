"""Symmetric encryption for bot secrets at rest (Fernet; key derived from AGORA_INTERNAL_WEBHOOK_SECRET).

NEEDS_HUMAN: set a strong AGORA_INTERNAL_WEBHOOK_SECRET in production; rotating it invalidates stored bot keys.
"""
from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet

from agora.core.config import get_settings


def _fernet() -> Fernet:
    digest = hashlib.sha256(("agora-bots:" + get_settings().internal_webhook_secret).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt(token: str) -> str:
    return _fernet().decrypt(token.encode()).decode()
