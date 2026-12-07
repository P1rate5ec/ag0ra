"""Functions other modules may call. See README.md."""
from __future__ import annotations

from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import conversations, service
from .models import Affiliation, Inquiry, Invite, Message, Thread


def flag_enabled() -> bool:
    return service.flag_enabled()


def verified_labs_of(db: Session, user_id: str) -> list[dict[str, Any]]:
    """The user's own verified lab affiliations (for the user themselves only; never show to others)."""
    return [service.aff_view(a) for a in service.my_affiliations(db, user_id)]


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    """Own affiliations, inquiries, invites and threads. Only the user's OWN messages are exported."""
    threads = db.execute(select(Thread).where((Thread.candidate_id == user_id) | (Thread.member_id == user_id))).scalars().all()
    out_threads = []
    for t in threads:
        pid = t.candidate_pid if t.candidate_id == user_id else t.member_pid
        msgs = db.execute(select(Message).where(Message.thread_id == t.id, Message.author_pid == pid)).scalars()
        out_threads.append({"id": t.id, "role": "candidate" if t.candidate_id == user_id else "member",
                            "answers": t.answers if t.member_id == user_id else None,
                            "my_messages": [{"body": m.body, "created_at": m.created_at.isoformat()} for m in msgs]})
    return {
        "affiliations": verified_labs_of(db, user_id),
        "inquiries": [{"id": i.id, "lab_id": i.lab_id, "status": i.status}
                      for i in db.execute(select(Inquiry).where(Inquiry.candidate_id == user_id)).scalars()],
        "invites": [{"id": v.id, "status": v.status}
                    for v in db.execute(select(Invite).where(Invite.member_id == user_id)).scalars()],
        "threads": out_threads,
    }


def delete_user_data(db: Session, user_id: str) -> None:
    conversations.delete_for_user(db, user_id)
    db.execute(delete(Affiliation).where(Affiliation.user_id == user_id))
    db.flush()
