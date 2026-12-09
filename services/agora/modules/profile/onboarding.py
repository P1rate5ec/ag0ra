"""Short onboarding (Kimi V1 plan, phase 2 item 9): three chapters saved on the server, so a member can stop at any
point, reload or sign out, and resume where they left off; plus a preview of what other people see.

Chapters (each saved on its own, any order):
- `you`: display_name, bio, fields, methods, topics, career_stage
- `intent`: goals, open_questions, availability
- `connect`: visibility (and agent_shareable, links); works import and feed link are separate, optional calls

Progress lives in `Profile.onboarding` (JSON, no migration): `chapters: {name: {saved_at, skipped}}`,
`current_chapter`, `finished_at`, `deferred_at`, next to the older step keys (`skipped`, `current`) that the
step endpoints (and the mobile app) still use.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from agora.core.errors import BadRequest
from agora.core.ids import utcnow
from agora.core.models import User

from . import service
from .models import Profile
from .schemas import ProfileIn

CHAPTERS: dict[str, tuple[str, ...]] = {
    "you": ("display_name", "bio", "fields", "methods", "topics", "career_stage"),
    "intent": ("goals", "open_questions", "availability"),
    "connect": ("visibility", "agent_shareable", "links"),
}
# Who the preview shows the profile to. Group members who are not connections see what any member sees: belonging
# to the same group grants nothing extra (profile.service.visible has no group rule).
AUDIENCES = ("signed_out", "member", "group_member", "follower", "connection")


def minimum_met(row: Profile | None) -> bool:
    """The minimum profile that makes discovery useful: a name plus at least one field or topic."""
    return bool(row and (row.display_name or "").strip() and (row.fields or row.topics))


def state(row: Profile | None) -> dict[str, Any]:
    """The older step state plus the chapter state. `completed` (used by the mobile gate and older clients) is also
    true once the member finished the chapter flow; `needs_onboarding` is what the web gate reads: false after
    finishing or after "I'll finish this later"."""
    out = service.onboarding_state(row)
    ob = (row.onboarding or {}) if row else {}
    saved = ob.get("chapters") or {}
    chapters = []
    for name, fields in CHAPTERS.items():
        entry = saved.get(name) or {}
        chapters.append({"chapter": name, "fields": list(fields), "saved": bool(entry.get("saved_at")),
                         "skipped": bool(entry.get("skipped")), "saved_at": entry.get("saved_at")})
    resume = next((c["chapter"] for c in chapters if not c["saved"]), None)
    finished = bool(ob.get("finished_at"))
    deferred = bool(ob.get("deferred_at"))
    completed = bool(out["completed"]) or finished
    return out | {
        "chapters": chapters, "resume_chapter": None if finished else resume,
        "current_chapter": ob.get("current_chapter"), "finished": finished, "deferred": deferred and not finished,
        "minimum_met": minimum_met(row), "completed": completed, "needs_onboarding": not (completed or deferred),
    }


def _mark(row: Profile, **changes: Any) -> None:
    # Reassign (never mutate in place) so the JSON column is seen as changed.
    row.onboarding = {**(row.onboarding or {}), **changes}


def save_chapter(db: Session, user_id: str, chapter: str, data: ProfileIn, skip: bool = False) -> dict[str, Any]:
    if chapter not in CHAPTERS:
        raise BadRequest("unknown chapter; one of: " + ", ".join(CHAPTERS))
    sent = set(data.model_dump(exclude_unset=True, exclude_none=True))
    extra = sent - set(CHAPTERS[chapter])
    if extra:
        raise BadRequest(f"fields not part of chapter {chapter}: {', '.join(sorted(extra))}")
    row = service.apply(db, user_id, ProfileIn() if skip else data)
    chapters = dict((row.onboarding or {}).get("chapters") or {})
    chapters[chapter] = {"saved_at": utcnow().isoformat(), "skipped": bool(skip)}
    _mark(row, chapters=chapters, current_chapter=chapter)
    db.flush()
    return state(row)


def finish(db: Session, user_id: str) -> dict[str, Any]:
    """Done with onboarding: the member lands in the app; anything left empty can be filled in from Profile."""
    row = service.ensure_row(db, user_id)
    _mark(row, finished_at=utcnow().isoformat())
    db.flush()
    return state(row)


def defer(db: Session, user_id: str) -> dict[str, Any]:
    """'I'll finish this later': everything saved so far stays; the app stops sending the member to onboarding and
    shows a reminder instead. Finishing later clears it."""
    row = service.ensure_row(db, user_id)
    _mark(row, deferred_at=utcnow().isoformat())
    db.flush()
    return state(row)


def preview(db: Session, user_id: str, levels: dict[str, str] | None = None) -> dict[str, Any]:
    """What each kind of viewer sees of the member's saved profile, with `levels` (unsaved visibility choices)
    applied. Uses the same filter as `profile.api.visible_profile`, so the preview cannot drift from the real view
    (tests/profile/test_onboarding_chapters.py checks each audience against visible_profile for a real viewer)."""
    if levels:
        bad = [k for k in levels if k not in service.CONTENT_FIELDS]
        if bad:
            raise BadRequest(f"unknown field: {bad[0]}")
    row = service.ensure_row(db, user_id)
    user = db.get(User, user_id)
    signed_out = None if service._is_minor(db, user_id) else service.filtered(
        row, user, follows=False, connected=False, levels=levels)
    member = service.filtered(row, user, follows=False, connected=False, levels=levels)
    views = {
        "signed_out": signed_out,
        "member": member,
        "group_member": member,
        "follower": service.filtered(row, user, follows=True, connected=False, levels=levels),
        "connection": service.filtered(row, user, follows=False, connected=True, levels=levels),
    }
    return {"audiences": [{"audience": a, "profile": views[a]} for a in AUDIENCES]}
