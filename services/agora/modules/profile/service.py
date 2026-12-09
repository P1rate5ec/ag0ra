"""Profile logic: save, onboarding progress, visibility filtering, mirroring to Zulip and Mastodon."""
from __future__ import annotations

import importlib
import json
import logging
from functools import lru_cache
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.config import get_settings
from agora.core.errors import BadRequest
from agora.core.models import User

from .models import Profile
from .schemas import OnboardingIn, ProfileIn

log = logging.getLogger("agora.profile")

CONTENT_FIELDS = (
    "display_name", "bio", "fields", "methods", "topics", "career_stage", "goals",
    "languages", "timezone", "open_questions", "availability", "links",
)
LEVELS = ("public", "followers", "matches", "private")
# OPSEC: research interests are not public unless the owner opts in. Only the display name (and the basics a
# researcher needs to be findable: languages, timezone) stay public by default. Matching uses the owner's own data.
DEFAULT_VISIBILITY = {f: "public" for f in CONTENT_FIELDS} | {
    f: "matches" for f in ("bio", "fields", "methods", "topics", "goals", "open_questions", "availability", "links")}
# Younger members (moderation.api.is_minor): nothing is public by default; connections see what adults' matches see.
MINOR_DEFAULT_VISIBILITY = {f: "matches" for f in CONTENT_FIELDS}
# step -> (fields in the step, fields required for the step to count as complete)
STEPS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "basics": (("display_name", "bio", "languages", "timezone"), ("display_name", "bio")),
    "research": (("fields", "methods", "topics"), ("fields",)),
    "goals": (("career_stage", "goals"), ("career_stage", "goals")),
    "open": (("open_questions", "availability"), ("open_questions",)),
    "links": (("links",), ("links",)),
}
OPTIONAL_STEPS = {"links"}


@lru_cache
def taxonomy() -> dict[str, list[str]]:
    return json.loads((Path(__file__).parent / "data" / "taxonomy.json").read_text())


def search_taxonomy(kind: str, q: str = "", limit: int = 30) -> list[str]:
    items = taxonomy().get(kind)
    if items is None:
        raise BadRequest("kind must be one of: " + ", ".join(taxonomy()))
    q = q.strip().lower()
    hits = [i for i in items if q in i.lower()] if q else list(items)
    hits.sort(key=lambda i: (not i.lower().startswith(q), i.lower()))
    return hits[:limit]


def get_row(db: Session, user_id: str) -> Profile | None:
    return db.execute(select(Profile).where(Profile.user_id == user_id)).scalar_one_or_none()


def ensure_row(db: Session, user_id: str) -> Profile:
    row = get_row(db, user_id)
    if row is None:
        user = db.get(User, user_id)
        row = Profile(user_id=user_id, display_name=(user.display_name if user else "") or "",
                      visibility={}, agent_shareable={}, onboarding={})
        db.add(row)
        db.flush()
    return row


_ABSENT = object()


def _moderation_api() -> Any:
    """The moderation api; `_ABSENT` only when the module is not installed outside production (the explicitly
    supported no-moderation development mode). Any other import failure raises, so callers fail closed (Kimi H5)."""
    try:
        return importlib.import_module("agora.modules.moderation.api")
    except ModuleNotFoundError as exc:
        if (exc.name or "").startswith("agora.modules.moderation") and not get_settings().is_production:
            return _ABSENT
        raise


def _is_minor(db: Session | None, user_id: str) -> bool:
    """Younger member? When that cannot be established, answer yes: the younger-member defaults are the safe ones."""
    if db is None:
        return True  # detached row: cannot check, so use the conservative defaults
    try:
        mod = _moderation_api()
        return False if mod is _ABSENT else bool(mod.is_minor(db, user_id))
    except Exception:
        log.warning("safety_check_failed check=is_minor", exc_info=True)
        return True


def defaults_for(row: Profile) -> dict[str, str]:
    return MINOR_DEFAULT_VISIBILITY if _is_minor(Session.object_session(row), row.user_id) else DEFAULT_VISIBILITY


def level_of(row: Profile, field: str) -> str:
    lvl = (row.visibility or {}).get(field) or defaults_for(row).get(field, "private")
    return lvl if lvl in LEVELS else "private"


def shareable(row: Profile, field: str) -> bool:
    """Agents may share a field only if the person said so; default: only fields that are public anyway."""
    explicit = (row.agent_shareable or {}).get(field)
    return bool(explicit) if explicit is not None else level_of(row, field) == "public"


def _is_filled(value: Any) -> bool:
    return bool(value)


def to_dict(row: Profile) -> dict[str, Any]:
    d: dict[str, Any] = {"user_id": row.user_id}
    for f in CONTENT_FIELDS:
        d[f] = getattr(row, f)
    return d


def full_view(row: Profile) -> dict[str, Any]:
    d = to_dict(row)
    d["visibility"] = {f: level_of(row, f) for f in CONTENT_FIELDS}
    d["agent_shareable"] = {f: shareable(row, f) for f in CONTENT_FIELDS}
    return d


def onboarding_state(row: Profile | None) -> dict[str, Any]:
    skipped = set((row.onboarding or {}).get("skipped", [])) if row else set()
    steps = []
    for name, (_, required) in STEPS.items():
        done = bool(row) and all(_is_filled(getattr(row, f)) for f in required)
        steps.append({"step": name, "complete": done, "skipped": name in skipped and not done,
                      "optional": name in OPTIONAL_STEPS})
    nxt = next((s["step"] for s in steps if not s["complete"] and not s["skipped"] and not s["optional"]), None)
    filled = sum(1 for f in CONTENT_FIELDS if row and _is_filled(getattr(row, f)))
    return {"steps": steps, "next_step": nxt, "completed": nxt is None,
            "completeness": round(filled / len(CONTENT_FIELDS), 2)}


def _screen(text: str) -> None:
    try:
        from agora.modules.moderation import api as mod

        allowed, reasons = mod.check_text(text)
    except Exception:  # noqa: BLE001 - moderation module may not exist yet
        return
    if not allowed:
        raise BadRequest("text not allowed: " + ", ".join(reasons))


def apply(db: Session, user_id: str, data: ProfileIn) -> Profile:
    row = ensure_row(db, user_id)
    changes = data.model_dump(exclude_unset=True, exclude_none=True)
    if not str(changes.get("display_name", "x")).strip():
        changes.pop("display_name")  # a blank name never replaces the member's name (review 736d350 #8)
    if "bio" in changes or "open_questions" in changes:
        _screen(" ".join([changes.get("bio", "")] + changes.get("open_questions", [])))
    vis = changes.pop("visibility", None)
    share = changes.pop("agent_shareable", None)
    changed: list[str] = []
    for key, value in changes.items():
        if getattr(row, key) != value:
            setattr(row, key, value)
            changed.append(key)
    for attr, patch in (("visibility", vis), ("agent_shareable", share)):
        if patch:
            bad = [k for k in patch if k not in CONTENT_FIELDS]
            if bad:
                raise BadRequest(f"unknown field: {bad[0]}")
            setattr(row, attr, {**(getattr(row, attr) or {}), **patch})
            changed.append(attr)
    if "display_name" in changed and row.display_name.strip():
        # The name a member chooses is the one every other screen shows (matching, requests, groups, notifications
        # read User.display_name); before LIVE-051 they kept the Keycloak name from the first sign-in.
        user = db.get(User, user_id)
        if user is not None:
            user.display_name = row.display_name.strip()
    db.flush()
    if changed:
        events.publish(db, "profile.updated", {"user_id": user_id})
        mirror(db, row)
    return row


def save_step(db: Session, user_id: str, body: OnboardingIn) -> dict[str, Any]:
    if body.step not in STEPS:
        raise BadRequest("unknown step; one of: " + ", ".join(STEPS))
    allowed = set(STEPS[body.step][0]) | {"visibility", "agent_shareable"}
    sent = set(body.data.model_dump(exclude_unset=True, exclude_none=True))
    if sent - allowed:
        raise BadRequest(f"fields not part of step {body.step}: {', '.join(sorted(sent - allowed))}")
    row = apply(db, user_id, body.data)
    skipped = set(row.onboarding.get("skipped", []))
    skipped.discard(body.step)
    if body.skip:
        skipped.add(body.step)
    row.onboarding = {**row.onboarding, "skipped": sorted(skipped), "current": body.step}
    db.flush()
    return onboarding_state(row)


def mirror(db: Session, row: Profile) -> None:
    """Queue a mirror of the public profile to the chat and feed engines, after commit (see mirror.py, audit N13)."""
    from . import mirror as _mirror

    _mirror.enqueue(db, row.user_id)


def _viewer_relation(db: Session, owner_id: str, viewer_id: str) -> tuple[bool, bool]:
    """(follows, connected). Both looked up lazily; missing modules mean False."""
    connected = follows = False
    try:
        from agora.modules.requests import api as req

        connected = bool(req.are_connected(db, owner_id, viewer_id))
    except Exception:  # noqa: BLE001
        log.debug("requests module unavailable")
    try:
        from agora.core.bridge import get_social_bridge

        owner, viewer = db.get(User, owner_id), db.get(User, viewer_id)
        if owner and viewer and owner.mastodon_account_id and viewer.mastodon_account_id:
            follows = owner.mastodon_account_id in get_social_bridge().following(viewer.mastodon_account_id)
    except Exception:  # noqa: BLE001
        log.debug("social lookup failed")
    if follows and not _teen_pair_ok(db, owner_id, viewer_id):
        follows = False  # third-pass N8: a feed follow that fails the teen rule is not a follower here
    return follows, connected


def _teen_pair_ok(db: Session, a: str, b: str) -> bool:
    """moderation.api.teen_pair_allowed; unknown means no (only used to withhold a follower-only field)."""
    try:
        from agora.modules.moderation.api import teen_pair_allowed

        return bool(teen_pair_allowed(db, a, b))
    except Exception:  # noqa: BLE001
        log.warning("safety_check_failed check=teen_pair")
        return False


def visible(db: Session, owner_id: str, viewer_id: str | None) -> dict[str, Any] | None:
    row = get_row(db, owner_id)
    if row is None:  # never opened their profile: the account name members already see elsewhere, nothing more
        u = db.get(User, owner_id)
        if u is None or u.status != "active" or _blocked(db, owner_id, viewer_id):
            return None
        if not viewer_id and _is_minor(db, owner_id):
            return None
        return {"user_id": owner_id, "display_name": u.display_name}
    if viewer_id == owner_id:
        return full_view(row)
    if _blocked(db, owner_id, viewer_id):
        return None
    if not viewer_id and _is_minor(db, owner_id):
        return None  # younger members' profiles are never shown to signed-out viewers
    user = db.get(User, owner_id)
    if user is not None and user.status in ("banned", "deleted", "deactivated"):
        return None
    follows = connected = False
    if viewer_id and any(level_of(row, f) in ("followers", "matches") for f in CONTENT_FIELDS):
        follows, connected = _viewer_relation(db, owner_id, viewer_id)
    return filtered(row, user, follows=follows, connected=connected)


def filtered(row: Profile, user: User | None, *, follows: bool, connected: bool,
             levels: dict[str, str] | None = None) -> dict[str, Any]:
    """The fields a viewer with this relation sees. `levels` overrides the saved visibility (onboarding preview of
    choices not saved yet); the row itself is never changed."""
    out: dict[str, Any] = {"user_id": row.user_id}
    for f in CONTENT_FIELDS:
        lvl = (levels or {}).get(f) or level_of(row, f)
        ok = lvl == "public" or (lvl == "followers" and (follows or connected)) or (lvl == "matches" and connected)
        if ok:
            out[f] = getattr(row, f)
    if not out.get("display_name") and user is not None:
        # A hidden profile name falls back to the account name, which requests, groups and matching already show.
        out["display_name"] = user.display_name
    return out


def _blocked(db: Session, owner_id: str, viewer_id: str | None) -> bool:
    """Blocked either way? When that cannot be established, answer yes (hide the profile)."""
    if not viewer_id or viewer_id == owner_id:
        return False
    try:
        mod = _moderation_api()
        return False if mod is _ABSENT else bool(mod.is_blocked(db, owner_id, viewer_id))
    except Exception:
        log.warning("safety_check_failed check=is_blocked", exc_info=True)
        return True


MATCH_FIELDS = ("bio", "fields", "methods", "topics", "career_stage", "goals", "open_questions", "languages")


def _fields_text(values: dict[str, Any]) -> str:
    parts: list[str] = []
    for f in MATCH_FIELDS:
        v = values.get(f)
        if v:
            parts.append(f"{f.replace('_', ' ')}: " + (", ".join(v) if isinstance(v, list) else str(v)))
    return "\n".join(parts)


def matching_view(db: Session, user_id: str) -> dict[str, Any] | None:
    """The fields the member lets matching use: every field not marked private (audit N4). None if never saved."""
    row = get_row(db, user_id)
    if row is None:
        return None
    return {"user_id": user_id} | {f: getattr(row, f) for f in CONTENT_FIELDS if level_of(row, f) != "private"}


def hidden_from_matching(db: Session, user_id: str) -> bool:
    """True when the member marked every research field private: they are then neither suggested nor found by
    meaning-based search (audit N4: no fallback to the raw profile)."""
    row = get_row(db, user_id)
    return row is not None and all(level_of(row, f) == "private" for f in MATCH_FIELDS)


def text_for_embedding(db: Session, user_id: str) -> str:
    view = matching_view(db, user_id)
    return _fields_text(view) if view else ""


def public_text(db: Session, user_id: str) -> str:
    """Text of the fields a signed-out stranger may see (younger members: nothing). Used for the public search vector."""
    view = visible(db, user_id, None)
    return _fields_text(view) if view else ""


def agent_view(db: Session, user_id: str) -> dict[str, Any] | None:
    """Only the fields the person let their AI agent share."""
    row = get_row(db, user_id)
    if row is None:
        return None
    return {"user_id": user_id} | {f: getattr(row, f) for f in CONTENT_FIELDS if shareable(row, f)}


def erase(db: Session, user_id: str) -> None:
    from .models import Persona

    for model in (Profile, Persona):
        for r in db.execute(select(model).where(model.user_id == user_id)).scalars():
            db.delete(r)
    db.flush()
