"""Teen protection for messages typed in the chat engine (audit C3).

Every chat message the bridge sees becomes one `chat.message` event (`bridge/inbound.py`: outgoing webhook and the
poller; with the realm's DM restriction every DM includes the bridge bot, so the poller sees all of them). The
moderation module already runs `check_text` on each one and opens a queue item when it fails (flag only: adults'
speech is never removed by the filter). This module adds the rule for conversations with a younger member:

  sender is an adult member (or an unknown engine account is ignored), at least one OTHER human in the conversation
  is a younger member (13-17, `moderation.api.is_minor`), and the filter matched a severe reason (moving to another
  app with contact details = `contact_harvesting`, or a `wordlist:` entry: threats, self-harm incitement, scams)
  -> the message is hidden in the engine (side-effect outbox, after commit), a moderator report with reason `minor`
  is filed, and the younger members get a notice without the text.

Spam-only matches and messages among adults keep the flag-only policy. Nothing here stores or logs message text.
"""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import Session

from agora.core import sideeffects
from agora.core.models import User

log = logging.getLogger("agora.chatfilter")
HIDE_KIND = "chatfilter.hide_message"


def severe(reasons: list[str]) -> list[str]:
    return [r for r in reasons if r == "contact_harvesting" or r.startswith(("wordlist:", "classifier:"))]


def _audience(db: Session, payload: dict[str, Any], sender_id: str) -> list[str]:
    if payload.get("is_dm"):
        ids = list(payload.get("recipient_user_ids") or [])
    elif payload.get("group_id"):
        from agora.core import groups

        ids = groups.member_ids(db, str(payload["group_id"]), humans_only=True)
    else:
        ids = []
    return [i for i in dict.fromkeys(ids) if i and i != sender_id]


def screen(db: Session, payload: dict[str, Any]) -> bool:
    """Apply the teen rule to one `chat.message`. Returns True when the message was hidden."""
    try:
        from agora.modules.moderation import api as moderation
    except ImportError:
        return False
    message_id, sender_id = str(payload.get("message_id") or ""), str(payload.get("user_id") or "")
    if not message_id or not sender_id:
        return False
    sender = db.get(User, sender_id)
    if sender is None or moderation.is_minor(db, sender_id):
        return False  # younger senders: the generic flag applies (no automatic removal of their speech)
    allowed, reasons = moderation.check_text(str(payload.get("text") or ""))
    hits = [] if allowed else severe(reasons)
    minors = [u for u in _audience(db, payload, sender_id) if moderation.is_minor(db, u)]
    if not minors:
        return False
    if payload.get("is_dm") and hasattr(moderation, "may_reach"):
        # A direct message to a younger member the sender may not reach (no connection or chosen shared group, or a
        # block): hidden whatever it says (third-pass audit N2: one may-reach rule for every contact path).
        unreachable = [u for u in minors if not moderation.may_reach(db, sender_id, u)]
        if unreachable:
            hits = [*hits, "teen_contact"]
    if not hits:
        return False
    sideeffects.enqueue(db, HIDE_KIND, {"message_id": message_id}, key=f"chatfilter:hide:{message_id}")
    moderation.report(db, None, "chat_message", message_id, "minor",  # type: ignore[arg-type]  # None = automatic
                      details=f"auto-hidden (teen protection) from sender {sender_id}: " + ", ".join(hits))
    from agora.core.notify import notify

    for uid in minors:
        notify(db, uid, "chat.hidden", "A message was hidden for your safety",
               "A moderator will review it. You can also block or report the sender.", {"message_id": message_id})
    from agora.core import events

    events.publish(db, "chatfilter.hidden", {"message_id": message_id, "sender_id": sender_id, "source": "teen_rule"})
    return True
