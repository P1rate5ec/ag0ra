"""The intro DM opened when a connect request is accepted: its text and the outbox handler body that opens it once.

`service.accept` only enqueues `requests.intro_dm` (key per interview); `handlers.py` registers the handler, which calls
`open_intro_dm` after commit. The nightly reconcile job re-queues interviews still without a DM (`reconcile_intro_dms`)."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events, sideeffects
from agora.core.bridge import get_chat_bridge
from agora.core.models import User

from .models import ConnectRequest, Interview
from .service import INTRO_DM, _aware, _blocked, _jitsi_url


def starter_questions(db: Session, a: str, b: str) -> list[str]:
    profiles: list[dict] = []
    try:
        from agora.modules.profile.api import get_profile

        profiles = [p for p in (get_profile(db, a), get_profile(db, b)) if p]
    except Exception:  # noqa: BLE001 - profile module may be missing
        profiles = []

    def items(key: str) -> list[list[str]]:
        out = []
        for p in profiles:
            v = p.get(key) or []
            out.append([str(x) for x in (v if isinstance(v, list) else [v]) if x])
        return out

    qs: list[str] = []
    topics, methods, oqs = items("topics"), items("methods"), items("open_questions")
    shared_topics = set(topics[0]).intersection(*topics[1:]) if len(topics) == 2 else set()
    if shared_topics:
        qs.append(f"You both work on {min(shared_topics)}. What drew each of you to it?")
    for lst in methods:
        if lst:
            qs.append(f"Which part of {lst[0]} would you most like a second opinion on?")
            break
    for lst in oqs:
        if lst:
            qs.append(f"One open question was: \"{lst[0][:120]}\". Where are you stuck on it?")
            break
    generic = [
        "What are you working on right now, in a sentence or two?",
        "What would a good collaboration with someone look like for you?",
        "What is one thing you could teach the other, and one thing you want to learn?",
        "How much time can you realistically give, and when are you free?",
    ]
    for g in generic:
        if len(qs) >= 4:
            break
        qs.append(g)
    return qs[:5]


def _intro_text(db: Session, req: ConnectRequest, interview_id: str) -> str:
    qs = starter_questions(db, req.from_user_id, req.to_user_id)
    when = f"\nProposed time: {_aware(req.proposed_time).isoformat()}\n" if req.proposed_time else ""
    return ("Welcome to your intro conversation on Agora. A few questions to get started:\n"
            + "\n".join(f"{i}. {q}" for i, q in enumerate(qs, 1))
            + f"{when}\nVideo call (Jitsi): {_jitsi_url(interview_id)}\n\n"
            "Afterwards you will each be asked, privately, whether it was a good fit.")


def open_intro_dm(db: Session, interview_id: str) -> str | None:
    """Outbox handler body: open the intro DM once per interview and store its id. Idempotent: the interview row is
    locked and a filled `conversation_id` means done. No DM between people who blocked each other since. Raises
    (so the outbox retries) when the chat engine fails or a chat account is not provisioned yet."""
    q = select(Interview).where(Interview.id == interview_id)
    if db.get_bind().dialect.name == "postgresql":
        q = q.with_for_update()
    iv = db.execute(q.execution_options(populate_existing=True)).scalar_one_or_none()
    if iv is None or iv.kind != "pair" or iv.conversation_id:
        return iv.conversation_id if iv else None
    req = db.get(ConnectRequest, iv.request_id) if iv.request_id else None
    a, b = (iv.participant_ids or [None, None])[:2]
    if req is None or not a or not b or _blocked(db, a, b):
        return None
    users = [db.get(User, a), db.get(User, b)]
    zids = [u.zulip_user_id for u in users if u and u.zulip_user_id]
    if len(zids) < 2:
        raise RuntimeError("chat account not provisioned yet")
    conv = get_chat_bridge().open_dm(zids, _intro_text(db, req, iv.id))
    iv.conversation_id = conv
    db.flush()
    events.publish(db, "request.intro_opened", {"request_id": req.id, "interview_id": iv.id, "conversation_id": conv})
    return conv


def reconcile_intro_dms(db: Session, limit: int = 500) -> int:
    """Nightly (reconcile module): re-queue intro DMs of open pair interviews that still have none (e.g. the outbox
    row went dead while an engine was down). Returns rows queued."""
    rows = db.execute(select(Interview.id).where(Interview.kind == "pair", Interview.status == "open",
                                                 Interview.conversation_id.is_(None)).limit(limit)).scalars().all()
    n = sum(1 for iid in rows if sideeffects.enqueue(db, INTRO_DM, {"interview_id": iid}, key=f"{INTRO_DM}:{iid}"))
    db.flush()
    return n
