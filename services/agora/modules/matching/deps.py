"""Lazy, failure-tolerant calls into other modules' api.py (they are built in parallel and may be missing).

Each helper returns a safe fallback when the other module is absent. Tests monkeypatch these helpers.
"""
from __future__ import annotations

import importlib
import logging
from typing import Any

from sqlalchemy.orm import Session

log = logging.getLogger("agora.matching")


def _api(module: str) -> Any | None:
    try:
        return importlib.import_module(f"agora.modules.{module}.api")
    except ImportError:
        return None


def get_profile(db: Session, user_id: str) -> dict | None:
    api = _api("profile")
    if api is None or not hasattr(api, "get_profile"):
        return None
    try:
        return api.get_profile(db, user_id)
    except Exception:
        log.exception("profile.get_profile failed")
        return None


def profile_text(db: Session, user_id: str) -> str:
    api = _api("profile")
    if api is None or not hasattr(api, "profile_text"):
        return ""
    try:
        return api.profile_text(db, user_id) or ""
    except Exception:
        log.exception("profile.profile_text failed")
        return ""


def matchable_profile(db: Session, user_id: str) -> dict | None:
    """Fields the member lets matching use (not private). Fails closed: missing module or error -> None (no labels)."""
    api = _api("profile")
    if api is None or not hasattr(api, "matchable_profile"):
        return None
    try:
        return api.matchable_profile(db, user_id)
    except Exception:
        log.exception("profile.matchable_profile failed")
        return None


def hidden_from_matching(db: Session, user_id: str) -> bool:
    """Member marked every research field private. Fails closed: an error means hidden."""
    api = _api("profile")
    if api is None or not hasattr(api, "hidden_from_matching"):
        return False
    try:
        return bool(api.hidden_from_matching(db, user_id))
    except Exception:
        log.exception("profile.hidden_from_matching failed")
        return True


def public_profile_text(db: Session, user_id: str) -> str:
    api = _api("profile")
    if api is None or not hasattr(api, "public_profile_text"):
        return ""
    try:
        return api.public_profile_text(db, user_id) or ""
    except Exception:
        log.exception("profile.public_profile_text failed")
        return ""


def visible_profile(db: Session, user_id: str, viewer_id: str | None) -> dict | None:
    """The other's profile as `viewer_id` may see it (None viewer: a signed-out stranger). None means unknown (module
    missing or failing); explanations then name nothing (fail closed, audit N4)."""
    api = _api("profile")
    if api is None or not hasattr(api, "visible_profile"):
        return None
    try:
        return api.visible_profile(db, user_id, viewer_id) or {}
    except Exception:
        log.exception("profile.visible_profile failed")
        return None


def works_for(db: Session, user_id: str) -> list[dict]:
    """The member's works. Fails closed on the flag: a work that does not say `unverified: False` counts as
    unverified (it may feed the vector, never co-authors or labels; see fingerprint.refresh)."""
    api = _api("integrations")
    if api is None or not hasattr(api, "works_for"):
        return []
    try:
        works = list(api.works_for(db, user_id) or [])
    except Exception:
        log.exception("integrations.works_for failed")
        return []
    return [{**w, "unverified": w.get("unverified") is not False} for w in works if isinstance(w, dict)]


def own_author_keys(db: Session, user_id: str) -> set[str] | None:
    """The member's own author keys from integrations (connection accounts + signed-in ORCID iD, normalised), or
    None when integrations cannot say (module missing or failing): fingerprint.own_keys then uses its heuristic."""
    api = _api("integrations")
    if api is None or not hasattr(api, "own_author_keys"):
        return None
    try:
        return {str(k) for k in api.own_author_keys(db, user_id) or ()}
    except Exception:
        log.exception("integrations.own_author_keys failed")
        return None


def blocked_ids(db: Session, user_id: str) -> set[str]:
    api = _api("moderation")
    if api is None or not hasattr(api, "blocked_ids"):
        return set()
    return set(api.blocked_ids(db, user_id) or ())


def is_blocked(db: Session, a: str, b: str) -> bool:
    api = _api("moderation")
    if api is None or not hasattr(api, "is_blocked"):
        return False
    return bool(api.is_blocked(db, a, b))


def connected_or_pending(db: Session, user_id: str) -> set[str]:
    """Accepted connections of `user_id` (pending requests are checked per pair with `has_pending`)."""
    api = _api("requests")
    if api is None or not hasattr(api, "connections_of"):
        return set()
    return set(api.connections_of(db, user_id) or ())


def has_pending(db: Session, a: str, b: str) -> bool:
    """An open connect request between a and b, in either direction."""
    api = _api("requests")
    if api is None or not hasattr(api, "has_pending"):
        return False
    return bool(api.has_pending(db, a, b) or api.has_pending(db, b, a))


def are_connected(db: Session, a: str, b: str) -> bool:
    api = _api("requests")
    if api is None or not hasattr(api, "are_connected"):
        return False
    return bool(api.are_connected(db, a, b))


def is_minor(db: Session, user_id: str) -> bool:
    """Younger member (moderation.api.is_minor, built on account.api). Missing module: False."""
    api = _api("moderation")
    if api is None or not hasattr(api, "is_minor"):
        return False
    return bool(api.is_minor(db, user_id))


def teen_pair_allowed(db: Session, a: str, b: str) -> bool:
    """False when exactly one of a, b is a younger member and they share no group (and are not connected)."""
    api = _api("moderation")
    if api is None or not hasattr(api, "teen_pair_allowed"):
        return True
    return bool(api.teen_pair_allowed(db, a, b))
