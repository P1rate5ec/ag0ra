"""Tables: the profile (source of truth for who a person is) and the optional pen-name persona."""
from __future__ import annotations

from sqlalchemy import Boolean, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class Profile(Base, IdMixin, TimestampMixin):
    __tablename__ = "profile_profiles"

    user_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(200), default="")
    bio: Mapped[str] = mapped_column(Text, default="")
    fields: Mapped[list] = mapped_column(JSONType, default=list)
    methods: Mapped[list] = mapped_column(JSONType, default=list)
    topics: Mapped[list] = mapped_column(JSONType, default=list)
    career_stage: Mapped[str] = mapped_column(String(32), default="")
    goals: Mapped[list] = mapped_column(JSONType, default=list)
    languages: Mapped[list] = mapped_column(JSONType, default=list)
    timezone: Mapped[str] = mapped_column(String(64), default="")
    open_questions: Mapped[list] = mapped_column(JSONType, default=list)
    availability: Mapped[str] = mapped_column(String(500), default="")
    links: Mapped[dict] = mapped_column(JSONType, default=dict)
    # field name -> public | followers | matches | private (missing = default for that field)
    visibility: Mapped[dict] = mapped_column(JSONType, default=dict)
    # field name -> bool: may this person's AI agent share the field with others
    agent_shareable: Mapped[dict] = mapped_column(JSONType, default=dict)
    # onboarding progress: {"current": "research", "skipped": ["links"]}
    onboarding: Mapped[dict] = mapped_column(JSONType, default=dict)


class Persona(Base, IdMixin, TimestampMixin):
    """A pen name with badges derived from the real profile. Never exposes user_id outside this module."""

    __tablename__ = "profile_personas"

    user_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    pen_name: Mapped[str] = mapped_column(String(60), unique=True, index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    show_badges: Mapped[list] = mapped_column(JSONType, default=list)  # subset of orcid | career | industry
    career_verified: Mapped[bool] = mapped_column(Boolean, default=False)  # set by a moderator after checking evidence
