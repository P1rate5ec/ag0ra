"""Publishing tables: manuscripts, versions, authors, deposits, open peer review, badges, overlay journals."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class PubManuscript(Base, IdMixin, TimestampMixin):
    __tablename__ = "publishing_manuscripts"

    group_id: Mapped[str] = mapped_column(String(64), index=True)
    created_by: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(500))
    abstract: Mapped[str] = mapped_column(Text, default="")
    fmt: Mapped[str] = mapped_column(String(12), default="markdown")  # markdown | latex
    keywords: Mapped[list] = mapped_column(JSONType, default=list)
    license: Mapped[str] = mapped_column(String(32), default="CC-BY-4.0")
    funding: Mapped[list] = mapped_column(JSONType, default=list)
    references: Mapped[list] = mapped_column(JSONType, default=list)
    # draft | ready | preprint_posted | under_review | reviewed | accepted
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    ledger_subject_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    doi: Mapped[str | None] = mapped_column(String(128), nullable=True)
    round: Mapped[int] = mapped_column(Integer, default=1)


class PubVersion(Base, IdMixin, TimestampMixin):
    __tablename__ = "publishing_versions"

    manuscript_id: Mapped[str] = mapped_column(String(64), index=True)
    number: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[str] = mapped_column(String(64))
    note: Mapped[str] = mapped_column(String(500), default="")
    seal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    doi: Mapped[str | None] = mapped_column(String(128), nullable=True)


class PubAuthor(Base, IdMixin, TimestampMixin):
    __tablename__ = "publishing_authors"

    manuscript_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(200))
    position: Mapped[int] = mapped_column(Integer, default=0)
    roles: Mapped[list] = mapped_column(JSONType, default=list)  # CRediT roles
    source: Mapped[str] = mapped_column(String(12), default="manual")  # ledger | manual
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    orcid_consent: Mapped[bool] = mapped_column(Boolean, default=False)
    journal_consent: Mapped[bool] = mapped_column(Boolean, default=False)


class PubDeposit(Base, IdMixin, TimestampMixin):
    __tablename__ = "publishing_deposits"

    manuscript_id: Mapped[str] = mapped_column(String(64), index=True)
    version_id: Mapped[str] = mapped_column(String(64))
    target: Mapped[str] = mapped_column(String(16))  # zenodo | arxiv | biorxiv | medrxiv
    status: Mapped[str] = mapped_column(String(24))  # published | package_prepared
    doi: Mapped[str | None] = mapped_column(String(128), nullable=True)
    record_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    package: Mapped[dict | None] = mapped_column(JSONType, nullable=True)
    orcid_results: Mapped[list] = mapped_column(JSONType, default=list)
    by_user: Mapped[str] = mapped_column(String(64))


class PubInvitation(Base, IdMixin, TimestampMixin):
    __tablename__ = "publishing_invitations"

    manuscript_id: Mapped[str] = mapped_column(String(64), index=True)
    reviewer_id: Mapped[str] = mapped_column(String(64), index=True)
    invited_by: Mapped[str] = mapped_column(String(64))
    round: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(12), default="invited")  # invited|accepted|declined|submitted
    anonymous: Mapped[bool] = mapped_column(Boolean, default=False)
    alias: Mapped[str] = mapped_column(String(32), default="")
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reminders: Mapped[int] = mapped_column(Integer, default=0)
    other_field: Mapped[bool] = mapped_column(Boolean, default=False)
    why: Mapped[str] = mapped_column(String(500), default="")


class PubCoiLog(Base, IdMixin, TimestampMixin):
    __tablename__ = "publishing_coi_log"

    manuscript_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    journal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    role: Mapped[str] = mapped_column(String(16))  # reviewer | editor
    reason: Mapped[str] = mapped_column(String(300))


class PubReview(Base, IdMixin, TimestampMixin):
    __tablename__ = "publishing_reviews"

    invitation_id: Mapped[str] = mapped_column(String(64), unique=True)
    manuscript_id: Mapped[str] = mapped_column(String(64), index=True)
    reviewer_id: Mapped[str] = mapped_column(String(64), index=True)
    round: Mapped[int] = mapped_column(Integer, default=1)
    summary: Mapped[str] = mapped_column(Text, default="")
    strengths: Mapped[str] = mapped_column(Text, default="")
    weaknesses: Mapped[str] = mapped_column(Text, default="")
    comments: Mapped[str] = mapped_column(Text, default="")
    recommendation: Mapped[str] = mapped_column(String(16))  # accept | minor | major | reject
    signed: Mapped[bool] = mapped_column(Boolean, default=True)
    doi: Mapped[str | None] = mapped_column(String(128), nullable=True)
    seal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    orcid_credit: Mapped[bool] = mapped_column(Boolean, default=False)


class PubResponse(Base, IdMixin, TimestampMixin):
    __tablename__ = "publishing_responses"

    review_id: Mapped[str] = mapped_column(String(64), index=True)
    manuscript_id: Mapped[str] = mapped_column(String(64), index=True)
    author_id: Mapped[str] = mapped_column(String(64))
    text: Mapped[str] = mapped_column(Text)


class PubBadge(Base, IdMixin, TimestampMixin):
    __tablename__ = "publishing_badges"

    manuscript_id: Mapped[str] = mapped_column(String(64), index=True)
    kind: Mapped[str] = mapped_column(String(24))  # peer_reviewed|open_data|open_code|replicated
    evidence: Mapped[dict] = mapped_column(JSONType, default=dict)
    evidence_sha256: Mapped[str] = mapped_column(String(64))
    seal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)


class PubJournal(Base, IdMixin, TimestampMixin):
    __tablename__ = "publishing_journals"

    name: Mapped[str] = mapped_column(String(200))
    field: Mapped[str] = mapped_column(String(100))
    issn: Mapped[str] = mapped_column(String(16), default="0000-0000")  # PLACEHOLDER until the ISSN centre assigns one
    policies: Mapped[dict] = mapped_column(JSONType, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="setup")  # setup | active
    created_by: Mapped[str] = mapped_column(String(64))


class PubBoardMember(Base, IdMixin, TimestampMixin):
    __tablename__ = "publishing_board"

    journal_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    role: Mapped[str] = mapped_column(String(24))  # editor_in_chief | handling_editor | board_member


class PubSubmission(Base, IdMixin, TimestampMixin):
    __tablename__ = "publishing_submissions"

    journal_id: Mapped[str] = mapped_column(String(64), index=True)
    manuscript_id: Mapped[str] = mapped_column(String(64), index=True)
    version_id: Mapped[str] = mapped_column(String(64))
    selected_by: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="selected")  # selected|accepted|rejected|revise|published
    integrity: Mapped[dict] = mapped_column(JSONType, default=dict)
    doi: Mapped[str | None] = mapped_column(String(128), nullable=True)
    crossref: Mapped[dict | None] = mapped_column(JSONType, nullable=True)


class PubDecision(Base, IdMixin, TimestampMixin):
    __tablename__ = "publishing_decisions"

    submission_id: Mapped[str] = mapped_column(String(64), index=True)
    editor_id: Mapped[str] = mapped_column(String(64))
    decision: Mapped[str] = mapped_column(String(10))  # accept | reject | revise
    reasoning: Mapped[str] = mapped_column(Text)


class PubFigure(Base, IdMixin, TimestampMixin):
    """An uploaded figure image: only hashes and size are stored (not the image), for duplicate detection."""

    __tablename__ = "publishing_figures"

    manuscript_id: Mapped[str] = mapped_column(String(64), index=True)
    filename: Mapped[str] = mapped_column(String(200))
    sha256: Mapped[str] = mapped_column(String(64))
    phash: Mapped[str] = mapped_column(String(16), index=True)
    width: Mapped[int] = mapped_column(Integer, default=0)
    height: Mapped[int] = mapped_column(Integer, default=0)
    uploaded_by: Mapped[str] = mapped_column(String(64))
