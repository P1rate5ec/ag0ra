"""Who may send whom a connect request: blocks, the member's contact preferences, restricts and the protective rule
for younger members, all decided by `moderation.api.can_request` (imported lazily). Fails closed: without the moderation module (or its
`can_request`) no request can be checked, so none is sent (503) rather than landing in the inbox unchecked."""
from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy.orm import Session

from agora.core.errors import Forbidden

INBOX, FILTERED = "inbox", "filtered"
FOLDERS = (INBOX, FILTERED)
GROUPS_ONLY = "This member only accepts requests from people they share a group with."
_PREFS_MESSAGES = {
    "groups": GROUPS_ONLY,  # same words as the younger-member rule, so a refusal never hints at anyone's age
    "fields": "This member only accepts requests from people in their fields.",
}
NOT_ACCEPTING = "This member isn't accepting connect requests right now."


def folder_for(db: Session, from_id: str, to_id: str) -> str:
    """The folder the request lands in, or Forbidden with a neutral message. Restricted senders are never told."""
    try:
        from agora.modules.moderation import api as mod
    except ImportError as exc:
        raise HTTPException(status_code=503, detail="safety checks are unavailable; try again later") from exc
    can = getattr(mod, "can_request", None)
    if can is None:
        raise HTTPException(status_code=503, detail="safety checks are unavailable; try again later")
    ok, code = can(db, from_id, to_id)
    if ok:
        return FILTERED if code == "filtered" else INBOX
    if code == "blocked":
        raise Forbidden("you cannot send a request to this user")
    if code == "teen_protection":
        raise Forbidden(getattr(mod, "TEEN_MESSAGE", GROUPS_ONLY))
    allow = (mod.contact_prefs(db, to_id) or {}).get("allow") if hasattr(mod, "contact_prefs") else None
    raise Forbidden(_PREFS_MESSAGES.get(str(allow), NOT_ACCEPTING))
