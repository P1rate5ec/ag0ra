"""Functions other modules may call. See README.md."""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from . import mirror as _mirror
from . import persona as _persona
from . import service


def get_profile(db: Session, user_id: str) -> dict[str, Any] | None:
    """Raw profile (no visibility filtering) for internal use: matching, agents' owner view. None if never saved."""
    row = service.get_row(db, user_id)
    return service.to_dict(row) if row else None


def profile_text(db: Session, user_id: str) -> str:
    """Text used for embeddings. Fields the person marked private are left out."""
    return service.text_for_embedding(db, user_id)


def matchable_profile(db: Session, user_id: str) -> dict[str, Any] | None:
    """The fields the member lets matching use (every field not marked private). None if never saved."""
    return service.matching_view(db, user_id)


def hidden_from_matching(db: Session, user_id: str) -> bool:
    """True when every research field is private: the member is not suggested and not found by meaning."""
    return service.hidden_from_matching(db, user_id)


def public_profile_text(db: Session, user_id: str) -> str:
    """Text of the fields a signed-out stranger may see (younger members: empty)."""
    return service.public_text(db, user_id)


def visible_profile(db: Session, user_id: str, viewer_id: str | None) -> dict[str, Any] | None:
    """The profile as `viewer_id` may see it (None if missing or blocked)."""
    return service.visible(db, user_id, viewer_id)


def agent_profile(db: Session, user_id: str) -> dict[str, Any] | None:
    """Only the fields the person allowed their AI agent to share (agent_shareable)."""
    return service.agent_view(db, user_id)


def persona_for(db: Session, user_id: str) -> dict[str, Any] | None:
    """{persona_id, pen_name, badges, is_pseudonym} for the user's pen name, or None. Never includes the real identity."""
    return _persona.persona_for(db, user_id)


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    row = service.get_row(db, user_id)
    out: dict[str, Any] = {"profile": service.full_view(row) if row else None, "onboarding": row.onboarding if row else None}
    try:
        out["persona"] = _persona.mine(db, user_id)
    except Exception:  # noqa: BLE001 - no pen name
        out["persona"] = None
    return out


def reconcile_mirrors(db: Session) -> dict[str, int]:
    """Job: re-send each member's public profile to the chat and feed engines once a day (audit N13)."""
    return _mirror.reconcile_mirrors(db)


PERIODIC_JOBS = [("profile.reconcile_mirrors", reconcile_mirrors, 3600)]
