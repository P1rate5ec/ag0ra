"""Private video rooms on our Jitsi, through the shared signer `agora.core.meetings` (see its docstring for the
claims). Room names are random and lowercase; the join URL carries a short-lived, per-viewer JWT when
AGORA_JITSI_APP_SECRET is set. LiveKit is a later option: swap `room_for` for a LiveKit minter with the same shape.
"""
from __future__ import annotations

from agora.core import meetings

TOKEN_MINUTES = 90  # a help session can run long; the token is only checked when joining


def new_room_name() -> str:
    return meetings.new_room("oms")


def room_for(room: str, user_id: str, display_name: str, moderator: bool, recording: bool) -> dict:
    j = meetings.join_url(room, user_id, display_name, moderator, minutes=TOKEN_MINUTES,
                          features={"recording": recording})
    hash_cfg = "#config.startWithVideoMuted=false&config.fileRecordingsEnabled=" + ("true" if recording else "false")
    return {"provider": "jitsi", "room": j["room"], "url": j["url"] + hash_cfg, "jwt": j["jwt"],
            "jwt_expires_minutes": TOKEN_MINUTES if j["jwt"] else None, "camera_hint": "rear",
            "recording_allowed": recording}
