"""Small shared HTTP helpers for the Zulip and Mastodon clients."""
from __future__ import annotations

from typing import Any


class BridgeError(RuntimeError):
    """A Zulip or Mastodon call failed. Never carries credentials or message bodies."""

    def __init__(self, what: str, status: int | None = None, detail: str = ""):
        super().__init__(f"{what} failed" + (f" ({status})" if status else "") + (f": {detail}" if detail else ""))
        self.status = status
        self.detail = detail


def error_detail(resp: Any) -> str:
    try:
        body = resp.json()
        return str(body.get("msg") or body.get("error") or "")[:200]
    except Exception:  # noqa: BLE001
        return ""
