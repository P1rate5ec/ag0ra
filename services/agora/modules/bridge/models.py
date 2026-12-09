"""Bridge tables: per-user Mastodon tokens, seen chat message ids and poller cursors."""
from __future__ import annotations

from sqlalchemy import String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, TimestampMixin


class MastodonToken(Base, IdMixin, TimestampMixin):
    __tablename__ = "bridge_mastodon_tokens"

    account_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    token: Mapped[str] = mapped_column(Text)  # server-side only; never returned by any route or logged
    scopes: Mapped[str] = mapped_column(String(200), default="read write follow")


class ChatSeen(Base, IdMixin, TimestampMixin):
    """Chat message ids already turned into `chat.message` (the webhook and the poller may both see one message)."""
    __tablename__ = "bridge_chat_seen"

    message_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)


class Cursor(Base, IdMixin, TimestampMixin):
    """Where a poller stopped: `chat` (last chat message id) or `feed:<account id>` (last notification id)."""
    __tablename__ = "bridge_cursors"

    name: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    value: Mapped[str] = mapped_column(String(64), default="")


class WebhookDelivery(Base, IdMixin, TimestampMixin):
    """Webhook deliveries already accepted (audit M4): a replay of the same signed body is acknowledged, not re-run.
    `key` is "<source>:<sha256 of the raw body>". Rows older than the freshness window are purged."""
    __tablename__ = "bridge_webhook_deliveries"

    key: Mapped[str] = mapped_column(String(100), unique=True, index=True)
