"""Lazy access to other modules (parallel build: any of them may be missing or older) and shared lookups."""
from __future__ import annotations

import importlib
import logging
from types import ModuleType
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import groups as core_groups
from agora.core.models import User

log = logging.getLogger("agora.search")


def lazy(path: str) -> ModuleType | None:
    """Import `agora.modules.<path>` or return None when that module is not there (yet)."""
    try:
        return importlib.import_module(f"agora.modules.{path}")
    except Exception:  # noqa: BLE001 - a missing or broken module just switches that source off
        return None


class Unavailable(Exception):
    """This source cannot be searched here; the message is shown to the member."""


def blocked(db: Session, user_id: str, strict: bool = False) -> set[str]:
    """Users blocked by, or blocking, `user_id` (both directions). `strict` (groups, posts, papers, messages): when
    blocks cannot be read the source is reported unavailable instead of showing results that may include blocked
    people (fail closed). People search keeps its own handling (owned by the matching/people-search lane)."""
    mod = lazy("moderation.api")
    if mod is None:
        if strict:
            raise Unavailable("Search is not available right now. Try again later.")
        return set()
    try:
        return set(mod.blocked_ids(db, user_id))
    except Exception as exc:
        log.warning("search: block lookup failed")
        if strict:
            raise Unavailable("Search is not available right now. Try again later.") from exc
        return set()


def teen_hidden(db: Session, viewer_id: str, author_ids: set[str]) -> set[str]:
    """Authors who are 13 to 17 and whom the viewer may not reach under the teen rule (moderation.teen_pair_allowed).
    Fails closed: without the moderation module every younger author is hidden; on error the source is unavailable."""
    mod = lazy("moderation.api")
    out: set[str] = set()
    try:
        for uid in author_ids:
            if uid == viewer_id:
                continue
            if mod is None:
                acct = lazy("account.api")
                if acct is not None and _flag(acct, "is_member", db, uid) and not _flag(acct, "is_adult", db, uid):
                    out.add(uid)
                continue
            if mod.is_minor(db, uid) and not mod.teen_pair_allowed(db, viewer_id, uid):
                out.add(uid)
    except Exception as exc:
        log.warning("search: teen check failed")
        raise Unavailable("Search is not available right now. Try again later.") from exc
    return out


def users_by(db: Session, column: Any, values: set[str]) -> dict[str, User]:
    """{value of `column`: User} for the given values (one query)."""
    vals = [v for v in values if v]
    if not vals:
        return {}
    rows = db.execute(select(User).where(column.in_(vals))).scalars().all()
    return {str(getattr(u, column.key)): u for u in rows}


def _flag(mod: ModuleType | None, name: str, db: Session, user_id: str) -> bool:
    fn = getattr(mod, name, None) if mod else None
    try:
        return bool(fn(db, user_id)) if fn else False
    except Exception:  # noqa: BLE001
        return False


def shares_group(db: Session, a: str, b: str) -> bool:
    mine = {g.id for g in core_groups.groups_of(db, a)}
    return bool(mine) and any(g.id in mine for g in core_groups.groups_of(db, b))


def may_find(db: Session, viewer_id: str, target_id: str) -> bool:
    """Teen protection for people search. Prefer the safety builder's helper when it exists; otherwise an adult
    finds a younger member only when they already share a group."""
    mod = lazy("moderation.api")
    for name in ("can_discover", "can_contact", "can_request"):
        fn = getattr(mod, name, None) if mod else None
        if fn is None:
            continue
        try:
            out = fn(db, viewer_id, target_id)
        except Exception:  # noqa: BLE001 - unexpected signature: fall back to our own rule
            break
        return bool(out[0] if isinstance(out, tuple) else out)
    acct = lazy("account.api")
    if _flag(acct, "is_adult", db, viewer_id) and _flag(acct, "is_member", db, target_id) \
            and not _flag(acct, "is_adult", db, target_id):
        return shares_group(db, viewer_id, target_id)
    return True


def discoverable_by_email(db: Session, user_id: str) -> bool:
    """The member's own opt-in; missing setting or module means no."""
    acct = lazy("account.api")
    fn = getattr(acct, "privacy_prefs", None) if acct else None
    if fn is None:
        return False
    try:
        prefs = fn(db, user_id) or {}
    except Exception:  # noqa: BLE001
        return False
    val = prefs.get("discoverable_by_email") if isinstance(prefs, dict) else getattr(prefs, "discoverable_by_email", False)
    return val is True
