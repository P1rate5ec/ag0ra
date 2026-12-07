"""Functions other modules may call."""
from __future__ import annotations

from sqlalchemy.orm import Session

from . import service


def ask_question(db: Session, asker_id: str, text: str, tags: list[str] | None = None, k: int = service.DEFAULT_K) -> str:
    """Route an anonymous question to relevant groups' Doorman inboxes. Returns the question id."""
    return service.ask(db, asker_id, text, tags or [], k).id


def tally_for(db: Session, question_id: str, asker_id: str) -> dict:
    """The no-names tally (released only once k groups responded). 404 unless `asker_id` asked it."""
    return service.question_view(db, question_id, asker_id)
