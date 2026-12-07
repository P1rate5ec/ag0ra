"""Tables for "Has Anyone Tried This?".

Answers are stored WITHOUT a group id so that even a database reader cannot link an answer to a group.
Deliveries (the Doorman inbox rows) know the group, but they are only shown to that group's members.
"""
from __future__ import annotations

from sqlalchemy import Boolean, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, EmbeddingType, IdMixin, JSONType, TimestampMixin


class TallyGroupSettings(Base, IdMixin, TimestampMixin):
    __tablename__ = "tally_group_settings"

    group_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    opted_out: Mapped[bool] = mapped_column(Boolean, default=False)
    topics: Mapped[list] = mapped_column(JSONType, default=list)


class TallyNote(Base, IdMixin, TimestampMixin):
    """A group's private notes index (entered by members). Never shown outside the group."""

    __tablename__ = "tally_notes"

    group_id: Mapped[str] = mapped_column(String(64), index=True)
    created_by: Mapped[str] = mapped_column(String(64))
    text: Mapped[str] = mapped_column(Text)
    vector: Mapped[list | None] = mapped_column(EmbeddingType(), nullable=True)


class TallyQuestion(Base, IdMixin, TimestampMixin):
    __tablename__ = "tally_questions"

    asker_id: Mapped[str] = mapped_column(String(64), index=True)
    text: Mapped[str] = mapped_column(Text)
    tags: Mapped[list] = mapped_column(JSONType, default=list)
    k: Mapped[int] = mapped_column(Integer, default=3)
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | closed


class TallyDelivery(Base, IdMixin, TimestampMixin):
    """One question in one group's Doorman inbox."""

    __tablename__ = "tally_deliveries"

    question_id: Mapped[str] = mapped_column(String(64), index=True)
    group_id: Mapped[str] = mapped_column(String(64), index=True)
    # pending | answered | counted | silent
    status: Mapped[str] = mapped_column(String(16), default="pending")
    ai_draft: Mapped[str | None] = mapped_column(Text, nullable=True)


class TallyAnswer(Base, IdMixin):
    """A released-to-the-tally answer. Deliberately no group id and no user id; no timestamp either."""

    __tablename__ = "tally_answers"

    question_id: Mapped[str] = mapped_column(String(64), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # answer | count
    tried: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    outcome: Mapped[str | None] = mapped_column(String(32), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
