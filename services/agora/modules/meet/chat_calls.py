"""Meeting kind `chat`: the chat engine's call button (third-pass audit N7).

The chat engine's Jitsi integration only builds `<JITSI_SERVER_URL>/<random 15-digit id>` and cannot sign a token, and
Agora's Jitsi admits only tokens Agora signs. So the engine's JITSI_SERVER_URL is Agora's `https://app.<DOMAIN>/meet/chat`
(infra/docker-compose.yml, pinned per organization by bridge/realm_policy.py): the call button links to
`/meet/chat/<id>`, and that page asks `GET /v1/meet/chat/<id>` for a short-lived signed link to Agora's Jitsi.

Who may join: any signed-in, active, age-checked human member who has the link (the engine posts it only inside the
conversation where the call was started, as the public service did, but now on Agora's server with no peer-to-peer
media). Nobody moderates by default (Jitsi's own first-participant rule applies). The room is an HMAC of the id under
the server key (`room_for_ref`, prefix `chat`), so it never collides with another kind's room and the id alone does
not name it.
"""
from __future__ import annotations

import re

from sqlalchemy.orm import Session

from agora.core import meetings
from agora.core.models import User

KIND = "chat"
_ID = re.compile(r"^[0-9]{6,20}$")


def resolve(db: Session, ref: str, viewer_id: str) -> meetings.MeetingAccess | None:
    if not _ID.fullmatch(ref or ""):
        return None
    u = db.get(User, viewer_id)
    if u is None or u.is_agent or u.status != "active" or not (u.age_checked or u.adult_confirmed):
        return None
    return meetings.MeetingAccess(room=meetings.room_for_ref(KIND, ref, prefix=KIND), moderator=False)


meetings.register_resolver(KIND, resolve)
