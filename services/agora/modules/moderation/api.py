"""What other modules may call. Import lazily and degrade gracefully if this module is missing."""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from . import safety as _safety
from . import service
from .filter import check_text as _check_text


def is_blocked(db: Session, a: str, b: str) -> bool:
    """True if either user blocked the other."""
    return service.is_blocked(db, a, b)


def blocked_ids(db: Session, user_id: str) -> set[str]:
    """Ids of users blocked by, or blocking, `user_id`."""
    return service.blocked_ids(db, user_id)


def check_text(text: str) -> tuple[bool, list[str]]:
    """(allowed, reasons). Conservative filter; see filter.py."""
    return _check_text(text)


def allow_action(db: Session, user_id: str, action: str, limit: int, per_seconds: int) -> bool:
    """DB-backed sliding-window rate limit. Records the attempt when allowed."""
    return service.allow_action(db, user_id, action, limit, per_seconds)


def report(db: Session, reporter_id: str, kind: str, target_id: str, reason: str, details: str = "") -> str:
    """File a report into the moderation queue. Returns the report id. kind: user|chat_message|feed_status|profile|group|agent|other."""
    return service.create_report(db, reporter_id, kind, target_id, reason, details).id


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    """This module's data about the user (GDPR export)."""
    return service.export_user_data(db, user_id)


# ---- personal safety controls (see safety.py). None of these remove anyone's speech.
def muted_ids(db: Session, user_id: str) -> set[str]:
    """Ids the member muted: hide their posts and messages from this member only."""
    return _safety.muted_ids(db, user_id)


def restricted_ids(db: Session, user_id: str) -> set[str]:
    """Ids the member restricted: their connect requests go silently to the filtered folder."""
    return _safety.restricted_ids(db, user_id)


def muted_words(db: Session, user_id: str) -> list[str]:
    """The member's active muted words/phrases (lower-cased; expired ones left out)."""
    return _safety.muted_words(db, user_id)


def text_is_muted(words: list[str], text: str) -> bool:
    """True if `text` contains one of `words` as a whole word or phrase (case-insensitive)."""
    return _safety.text_is_muted(words, text)


def contact_prefs(db: Session, user_id: str) -> dict[str, Any]:
    """{allow: everyone|fields|groups|nobody, outside: filter|refuse, limited: bool}."""
    return _safety.contact_prefs(db, user_id)


def can_request(db: Session, sender: str, target: str) -> tuple[bool, str]:
    """(False, blocked|teen_protection|not_accepting) refuse; (True, filtered) silent filtered folder; (True, ok)."""
    return _safety.can_request(db, sender, target)


TEEN_MESSAGE = _safety.TEEN_MESSAGE


def is_minor(db: Session, user_id: str) -> bool:
    """Passed the 13+ check but not 18+ (account.api.is_member and not is_adult). The one place this rule lives."""
    return _safety.is_minor(db, user_id)


def share_group(db: Session, a: str, b: str) -> bool:
    """Both are members of a group that is not self-join (discuss groups do not count)."""
    return _safety.share_group(db, a, b)


def teen_pair_allowed(db: Session, a: str, b: str) -> bool:
    """False when exactly one is a younger member and they neither share a group nor are connected."""
    return _safety.teen_pair_allowed(db, a, b)
