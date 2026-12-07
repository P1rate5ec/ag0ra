"""Functions other modules may call. See README.md."""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import conversations, crypto, service
from .models import Adviser, Conversation, EarMessage, EarRequest


def is_tied(db: Session, a: str, b: str) -> bool:
    """Arm's-length check: shared group, connection, co-authorship or same institution domain."""
    from .ties import TieInfo

    return TieInfo(db).tied(a, b)


def purge_expired(db: Session) -> int:
    """Daily job: delete message bodies of expired conversations."""
    return conversations.purge_expired(db)


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    adv = db.execute(select(Adviser).where(Adviser.user_id == user_id)).scalar_one_or_none()
    reqs = db.execute(select(EarRequest).where(EarRequest.requester_id == user_id)).scalars().all()
    convs = db.execute(select(Conversation).where((Conversation.requester_id == user_id)
                                                  | (Conversation.adviser_id == user_id))).scalars().all()
    out_convs = []
    for c in convs:
        pid = c.requester_pid if c.requester_id == user_id else c.adviser_pid
        msgs = db.execute(select(EarMessage).where(EarMessage.conversation_id == c.id, EarMessage.author_pid == pid)).scalars()
        out_convs.append({"id": c.id, "role": "requester" if c.requester_id == user_id else "adviser",
                          "my_messages": [crypto.dec(m.body_enc) for m in msgs]})
    return {
        "adviser": service.adviser_view(adv) if adv else None,
        "requests": [{"id": r.id, "topics": r.topics, "situation": crypto.dec(r.situation_enc),
                      "named_parties": crypto.dec_json(r.named_parties_enc), "status": r.status} for r in reqs],
        "conversations": out_convs,
    }


def delete_user_data(db: Session, user_id: str) -> None:
    conversations.delete_for_user(db, user_id)
