import uuid
from datetime import UTC, datetime


def new_id(prefix: str = "") -> str:
    """Opaque id, optionally prefixed (for example "usr_...")."""
    raw = uuid.uuid4().hex
    return f"{prefix}_{raw}" if prefix else raw


def utcnow() -> datetime:
    return datetime.now(UTC)
