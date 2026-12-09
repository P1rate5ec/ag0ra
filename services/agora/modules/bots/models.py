from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin
from agora.core.ids import utcnow


class Bot(Base, IdMixin, TimestampMixin):
    __tablename__ = "bots_bots"

    owner_user_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)  # None = system
    name: Mapped[str] = mapped_column(String(100))
    handle: Mapped[str] = mapped_column(String(40), unique=True, index=True)  # used as @handle
    description: Mapped[str] = mapped_column(String(500), default="")
    kind: Mapped[str] = mapped_column(String(16), default="third_party")  # builtin | third_party
    builtin_key: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    zulip_bot_user_id: Mapped[str | None] = mapped_column(String(64))
    zulip_bot_email: Mapped[str | None] = mapped_column(String(320))
    api_key_enc: Mapped[str | None] = mapped_column(String(500))  # encrypted, never returned
    webhook_url: Mapped[str | None] = mapped_column(String(500))
    webhook_secret_enc: Mapped[str | None] = mapped_column(String(500))  # encrypted; shown once at registration
    commands: Mapped[list] = mapped_column(JSONType, default=list)  # slash commands a third-party bot answers
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)  # active | disabled
    is_public: Mapped[bool] = mapped_column(Boolean, default=False, index=True)  # listed in the bot directory
    rate_limit_per_min: Mapped[int] = mapped_column(Integer, default=20)


class BotInstall(Base, IdMixin, TimestampMixin):
    __tablename__ = "bots_installs"
    __table_args__ = (UniqueConstraint("group_id", "bot_id", name="uq_bots_install"),)

    group_id: Mapped[str] = mapped_column(String(64), index=True)
    bot_id: Mapped[str] = mapped_column(String(64), index=True)
    installed_by: Mapped[str] = mapped_column(String(64))
    config: Mapped[dict] = mapped_column(JSONType, default=dict)
    state: Mapped[dict] = mapped_column(JSONType, default=dict)  # built-in bots keep their own bookkeeping here
    last_tick_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class BotCall(Base, IdMixin):
    """One delivery to a third-party bot; used for rate limiting. Holds no message text."""

    __tablename__ = "bots_calls"

    bot_id: Mapped[str] = mapped_column(String(64), index=True)
    group_id: Mapped[str] = mapped_column(String(64))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class SkillEntry(Base, IdMixin, TimestampMixin):
    __tablename__ = "bots_skills"

    group_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    kind: Mapped[str] = mapped_column(String(8))  # offer | want
    skill: Mapped[str] = mapped_column(String(100))


class SkillSwap(Base, IdMixin, TimestampMixin):
    __tablename__ = "bots_swaps"

    group_id: Mapped[str] = mapped_column(String(64), index=True)
    teacher_id: Mapped[str] = mapped_column(String(64), index=True)
    learner_id: Mapped[str] = mapped_column(String(64), index=True)
    skill: Mapped[str] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(16), default="proposed")  # proposed | scheduled | done
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reminded: Mapped[bool] = mapped_column(Boolean, default=False)


class BotDm(Base, IdMixin, TimestampMixin):
    """A direct-message conversation Agora opened between one member and one bot (the bridge bot is in it too).
    Lets inbound DMs in that conversation reach the bot, and makes opening it again return the same one."""

    __tablename__ = "bots_dms"
    __table_args__ = (UniqueConstraint("bot_id", "user_id", name="uq_bots_dm"),)

    bot_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    conversation_id: Mapped[str] = mapped_column(String(200), index=True)
