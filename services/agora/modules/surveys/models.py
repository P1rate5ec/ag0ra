"""Tables for polls and surveys.

Privacy shape (see README "Privacy model"):
- `SurveyResponse` has NO user id, NO group id and NO timestamp, only a day-free sequence number used for batch release.
  The only link back to a person is `respondent_tag`, a keyed hash (HMAC with the server secret and a per-survey salt),
  so a database reader without the server secret cannot tell who answered. The server recomputes it for the logged-in
  respondent only (one answer per person, withdrawal, account deletion).
- `SurveyStart` (anti-bot timing) uses the same tag and is deleted when the answer is submitted.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class Survey(Base, IdMixin, TimestampMixin):
    __tablename__ = "surveys_surveys"

    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    # audience: "group" (free poll inside one group) | "agora" (paid, targeted at opted-in members)
    audience: Mapped[str] = mapped_column(String(16), default="agora")
    group_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)  # group poll, or paying team
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    questions: Mapped[list] = mapped_column(JSONType, default=list)
    targeting: Mapped[dict] = mapped_column(JSONType, default=dict)  # {"fields": [...], "topics": [...]}
    # Research ethics
    consent_text: Mapped[str] = mapped_column(Text, default="")
    ethics: Mapped[dict] = mapped_column(JSONType, default=dict)  # board, protocol_id, approved, contact
    raw_export: Mapped[bool] = mapped_column(Boolean, default=False)  # respondents are told before answering
    retention_days: Mapped[int] = mapped_column(Integer, default=365)
    # Privacy thresholds
    min_k: Mapped[int] = mapped_column(Integer, default=10)
    max_responses: Mapped[int] = mapped_column(Integer, default=300)
    duration_days: Mapped[int] = mapped_column(Integer, default=30)
    # draft | live | closed | paused (reported) | removed (moderator)
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)
    price_minor: Mapped[int] = mapped_column(Integer, default=0)
    currency: Mapped[str] = mapped_column(String(3), default="CAD")
    paid: Mapped[bool] = mapped_column(Boolean, default=False)
    payer_wallet_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    salt: Mapped[str] = mapped_column(String(64))
    opens_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closes_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    response_seq: Mapped[int] = mapped_column(Integer, default=0)
    reports: Mapped[int] = mapped_column(Integer, default=0)
    # Survey-ads: labelled "Sponsored", named sponsor, reviewed by Agora staff before going live.
    sponsored: Mapped[bool] = mapped_column(Boolean, default=False)
    sponsor_name: Mapped[str] = mapped_column(String(200), default="")
    # none | pending | approved | rejected
    review_status: Mapped[str] = mapped_column(String(16), default="none", index=True)
    review_reason: Mapped[str] = mapped_column(String(64), default="")
    review_note: Mapped[str] = mapped_column(Text, default="")
    likes: Mapped[int] = mapped_column(Integer, default=0)
    dislikes: Mapped[int] = mapped_column(Integer, default=0)


class SurveyResponse(Base, IdMixin):
    """One anonymous answer set. Deliberately no user id, group id or timestamp."""

    __tablename__ = "surveys_responses"

    survey_id: Mapped[str] = mapped_column(String(64), index=True)
    respondent_tag: Mapped[str] = mapped_column(String(64), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    answers: Mapped[dict] = mapped_column(JSONType, default=dict)
    excluded: Mapped[bool] = mapped_column(Boolean, default=False)  # failed an attention check


class SurveyStart(Base, IdMixin):
    """When a respondent opened the survey (minimum-time check). Removed on submit."""

    __tablename__ = "surveys_starts"

    survey_id: Mapped[str] = mapped_column(String(64), index=True)
    respondent_tag: Mapped[str] = mapped_column(String(64), index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class SurveyReport(Base, IdMixin):
    """One report per person per survey (keyed tag, not user id)."""

    __tablename__ = "surveys_reports"

    survey_id: Mapped[str] = mapped_column(String(64), index=True)
    reporter_tag: Mapped[str] = mapped_column(String(64), index=True)
    reason: Mapped[str] = mapped_column(String(200), default="")


class SurveyReaction(Base, IdMixin):
    """Like (+1) or dislike (-1). Keyed tag, not user id, so reactions do not reveal who was targeted."""

    __tablename__ = "surveys_reactions"

    survey_id: Mapped[str] = mapped_column(String(64), index=True)
    reactor_tag: Mapped[str] = mapped_column(String(64), index=True)
    value: Mapped[int] = mapped_column(Integer)


class SurveyComment(Base, IdMixin, TimestampMixin):
    """A public comment, shown under the author's pen name (never the real name)."""

    __tablename__ = "surveys_comments"

    survey_id: Mapped[str] = mapped_column(String(64), index=True)
    author_id: Mapped[str] = mapped_column(String(64), index=True)
    text: Mapped[str] = mapped_column(Text)
    # visible | deleted (by author) | removed (by a moderator)
    status: Mapped[str] = mapped_column(String(16), default="visible")


class SurveyPrefs(Base, IdMixin, TimestampMixin):
    """A member's opt-in to being shown Agora-wide surveys. Off by default."""

    __tablename__ = "surveys_prefs"

    user_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    opted_in: Mapped[bool] = mapped_column(Boolean, default=False)
    # Optional extra interests used only for survey matching (in addition to profile fields/topics).
    interests: Mapped[list] = mapped_column(JSONType, default=list)
    # Within the opt-in, sponsored surveys are shown unless the member turns them off.
    show_sponsored: Mapped[bool] = mapped_column(Boolean, default=True)
