"""Journal-club video calls: a token-free Agora link per session, signed per viewer by the meet module.

`link(session_id)` is what is stored, posted and notified (`{AGORA_WEB_URL}/meet/journalclub/<session_id>`); the web
page there calls `GET /v1/meet/journalclub/<session_id>`, which asks `_meeting_access` whether the viewer may join.
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from agora.core import groups, meetings

from .models import ClubSession

MEETING_KIND = "journalclub"


def _meeting_access(db: Session, session_id: str, viewer_id: str) -> meetings.MeetingAccess | None:
    """Current members of the club's group; group admins moderate."""
    sess = db.get(ClubSession, session_id)
    if sess is None:
        return None
    m = groups.membership(db, sess.group_id, viewer_id)
    if m is None:
        return None
    return meetings.MeetingAccess(room=meetings.room_for_ref(MEETING_KIND, sess.id), moderator=m.role == "admin")


meetings.register_resolver(MEETING_KIND, _meeting_access)


def link(session_id: str) -> str:
    """The link to store or post: carries no token (rows from before this held a bare Jitsi URL; never shown now)."""
    return meetings.agora_link(MEETING_KIND, session_id)
