from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from agora.core import events, groups, meetings
from agora.core.bridge import get_chat_bridge, get_social_bridge
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.ids import new_id, utcnow
from agora.core.models import User
from agora.core.notify import notify

from . import gate
from .models import Connection, ConnectRequest, FitRating, Interview


def daily_cap() -> int:
    return int(os.environ.get("AGORA_REQUESTS_DAILY_CAP", "20"))


def rating_delay() -> timedelta:
    return timedelta(hours=float(os.environ.get("AGORA_REQUESTS_RATING_DELAY_HOURS", "24")))


def _pair(a: str, b: str) -> tuple[str, str]:
    return (a, b) if a < b else (b, a)


def _aware(dt: datetime | None) -> datetime | None:
    if dt is not None and dt.tzinfo is None:

        return dt.replace(tzinfo=UTC)
    return dt


# ---- lookups -----------------------------------------------------------------------------------

def are_connected(db: Session, a: str, b: str) -> bool:
    x, y = _pair(a, b)
    return db.execute(select(Connection.id).where(Connection.user_a == x, Connection.user_b == y)).first() is not None


def connections_of(db: Session, user_id: str) -> list[str]:
    rows = db.execute(select(Connection).where(or_(Connection.user_a == user_id, Connection.user_b == user_id))).scalars().all()
    return [c.user_b if c.user_a == user_id else c.user_a for c in rows]


def connection_details(db: Session, user_id: str) -> list[dict]:
    rows = db.execute(select(Connection).where(or_(Connection.user_a == user_id, Connection.user_b == user_id))).scalars().all()
    out = []
    for c in rows:
        other = c.user_b if c.user_a == user_id else c.user_a
        conv = None
        if c.request_id:
            conv = db.execute(select(Interview.conversation_id).where(
                Interview.request_id == c.request_id, Interview.kind == "pair")).scalars().first()
        out.append({"user_id": other, "display_name": _name(db, other), "conversation_id": conv})
    return out


def my_interviews(db: Session, user_id: str) -> list[dict]:
    """Interviews I take part in. Only my own rating state is exposed, never the other side's."""
    ivs = [iv for iv in db.execute(select(Interview).order_by(Interview.created_at.desc())).scalars().all()
           if user_id in (iv.participant_ids or [])]
    rated = set(db.execute(select(FitRating.interview_id).where(FitRating.rater_id == user_id)).scalars().all())
    now = _aware(utcnow())
    out = []
    for iv in ivs:
        others = [p for p in (iv.participant_ids or []) if p != user_id]
        can_rate = not (iv.kind == "group" and user_id == iv.newcomer_id)
        mine = iv.id in rated
        out.append({
            "id": iv.id, "kind": iv.kind, "conversation_id": iv.conversation_id, "jitsi_url": iv.jitsi_url,
            "created_at": iv.created_at, "rate_due_at": iv.rate_due_at, "status": iv.status,
            "other_user_id": others[0] if iv.kind == "pair" and others else None,
            "other_display_name": _name(db, others[0]) if iv.kind == "pair" and others else None,
            "group_id": iv.group_id, "newcomer_id": iv.newcomer_id,
            "my_rating_done": mine,
            "my_rating_due": can_rate and not mine and _aware(iv.rate_due_at) <= now,
        })
    return out


def has_pending(db: Session, a: str, b: str) -> bool:
    stmt = select(ConnectRequest.id).where(
        ConnectRequest.status == "pending",
        or_(
            (ConnectRequest.from_user_id == a) & (ConnectRequest.to_user_id == b),
            (ConnectRequest.from_user_id == b) & (ConnectRequest.to_user_id == a),
        ),
    )
    return db.execute(stmt).first() is not None


def _blocked(db: Session, a: str, b: str) -> bool:
    try:
        from agora.modules.moderation.api import is_blocked
    except ImportError:
        return False
    return bool(is_blocked(db, a, b))


def _name(db: Session, user_id: str) -> str:
    u = db.get(User, user_id)
    return (u.display_name if u else "") or "Someone"


# ---- requests ----------------------------------------------------------------------------------

def create_request(db: Session, from_id: str, to_id: str, note: str = "", proposed_time: datetime | None = None) -> ConnectRequest:
    if from_id == to_id:
        raise BadRequest("you cannot connect with yourself")
    target = db.get(User, to_id)
    if target is None or target.status in ("banned", "deleted"):
        raise NotFound("user not found")
    if target.is_agent:
        raise BadRequest("connect requests go to people, not AI agents")
    if _blocked(db, from_id, to_id):
        raise Forbidden("you cannot send a request to this user")
    if are_connected(db, from_id, to_id):
        raise Conflict("already connected")
    if has_pending(db, from_id, to_id):
        raise Conflict("a request is already pending between you")
    folder = gate.folder_for(db, from_id, to_id)  # contact prefs, restricts, younger-member rule (moderation.api)
    since = utcnow() - timedelta(hours=24)
    sent = db.execute(select(func.count()).select_from(ConnectRequest).where(
        ConnectRequest.from_user_id == from_id, ConnectRequest.created_at >= since)).scalar_one()
    if sent >= daily_cap():
        from fastapi import HTTPException

        raise HTTPException(status_code=429, detail="daily connect request limit reached")
    if note:
        try:
            from agora.modules.moderation.api import check_text

            allowed, _reasons = check_text(note)
            if not allowed:
                raise BadRequest("note not allowed")
        except ImportError:
            pass
    req = ConnectRequest(from_user_id=from_id, to_user_id=to_id, note=note, proposed_time=proposed_time, folder=folder)
    db.add(req)
    db.flush()
    if folder == gate.INBOX:  # filtered requests wait quietly; the sender is not told which folder it went to
        notify(db, to_id, "connect_request", "New connect request", f"{_name(db, from_id)} would like to connect.",
               {"request_id": req.id, "from_user_id": from_id})
    events.publish(db, "request.created", {"request_id": req.id, "from_user_id": from_id, "to_user_id": to_id})
    return req


def get_request(db: Session, request_id: str) -> ConnectRequest:
    req = db.get(ConnectRequest, request_id)
    if req is None:
        raise NotFound("request not found")
    return req


def list_requests(db: Session, user_id: str, incoming: bool, folder: str | None = None) -> list[ConnectRequest]:
    col = ConnectRequest.to_user_id if incoming else ConnectRequest.from_user_id
    stmt = select(ConnectRequest).where(col == user_id, ConnectRequest.status == "pending")
    if incoming:  # the recipient sees inbox and filtered separately; the sender's outgoing list never shows the folder
        stmt = stmt.where(ConnectRequest.folder == (folder or gate.INBOX))
    return list(db.execute(stmt.order_by(ConnectRequest.created_at.desc())).scalars().all())


def withdraw(db: Session, request_id: str, user_id: str) -> ConnectRequest:
    req = get_request(db, request_id)
    if req.from_user_id != user_id:
        raise NotFound("request not found")
    if req.status != "pending":
        raise Conflict("request is not pending")
    req.status, req.responded_at = "withdrawn", utcnow()
    return req


def decline(db: Session, request_id: str, user_id: str, note: str = "", share_note: bool = False) -> ConnectRequest:
    req = get_request(db, request_id)
    if req.to_user_id != user_id:
        raise NotFound("request not found")
    if req.status != "pending":
        raise Conflict("request is not pending")
    if note:
        try:
            from agora.modules.moderation.api import check_text

            allowed, _reasons = check_text(note)
        except ImportError:
            allowed = True
        if not allowed:
            raise BadRequest("note not allowed")
        req.decline_note, req.decline_note_shared = note, bool(share_note)
    req.status, req.responded_at = "declined", utcnow()
    return req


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


MEETING_KIND = "interview"


def _jitsi_url(interview_id: str) -> str:
    """The Agora link to the interview's call (no token): opening it fetches a fresh signed Jitsi link for that
    participant from `GET /v1/meet/interview/<id>` (core.meetings). Stored in `Interview.jitsi_url` and posted in chat."""
    return meetings.agora_link(MEETING_KIND, interview_id)


def _meeting_access(db: Session, interview_id: str, viewer_id: str) -> meetings.MeetingAccess | None:
    """Participants only; in a group interview the newcomer joins without moderator rights."""
    iv = db.get(Interview, interview_id)
    if iv is None or viewer_id not in (iv.participant_ids or []):
        return None
    if _blocked_from_call(db, iv, viewer_id):
        return None
    moderator = not (iv.kind == "group" and viewer_id == iv.newcomer_id)
    return meetings.MeetingAccess(room=meetings.room_for_ref(MEETING_KIND, iv.id), moderator=moderator)


def _blocked_from_call(db: Session, iv: Interview, viewer_id: str) -> bool:
    return iv.kind == "pair" and any(_blocked(db, viewer_id, p) for p in iv.participant_ids or [] if p != viewer_id)


meetings.register_resolver(MEETING_KIND, _meeting_access)


def accept(db: Session, request_id: str, user_id: str) -> tuple[ConnectRequest, Interview]:
    req = get_request(db, request_id)
    if req.to_user_id != user_id:
        raise NotFound("request not found")
    if req.status != "pending":
        raise Conflict("request is not pending")
    if _blocked(db, req.from_user_id, req.to_user_id):
        raise Forbidden("you cannot accept this request")
    req.status, req.responded_at = "accepted", utcnow()
    x, y = _pair(req.from_user_id, req.to_user_id)
    if not are_connected(db, x, y):
        db.add(Connection(user_a=x, user_b=y, request_id=req.id))
    users = [db.get(User, req.from_user_id), db.get(User, req.to_user_id)]
    zids = [u.zulip_user_id for u in users if u and u.zulip_user_id]
    iv_id = new_id()
    jitsi = _jitsi_url(iv_id)
    qs = starter_questions(db, req.from_user_id, req.to_user_id)
    when = f"\nProposed time: {_aware(req.proposed_time).isoformat()}\n" if req.proposed_time else ""
    text = ("Welcome to your intro conversation on Agora. A few questions to get started:\n"
            + "\n".join(f"{i}. {q}" for i, q in enumerate(qs, 1))
            + f"{when}\nVideo call (Jitsi): {jitsi}\n\nAfterwards you will each be asked, privately, whether it was a good fit.")
    conv = get_chat_bridge().open_dm(zids, text)
    iv = Interview(id=iv_id, kind="pair", request_id=req.id, conversation_id=conv, jitsi_url=jitsi,
                   participant_ids=[req.from_user_id, req.to_user_id], rate_due_at=utcnow() + rating_delay())
    db.add(iv)
    db.flush()
    for uid, other in ((req.from_user_id, req.to_user_id), (req.to_user_id, req.from_user_id)):
        notify(db, uid, "request_accepted", "You are connected",
               f"You and {_name(db, other)} are connected. Your intro chat is open.",
               {"request_id": req.id, "interview_id": iv.id, "conversation_id": conv})
    events.publish(db, "request.accepted", {"request_id": req.id, "from_user_id": req.from_user_id,
                                            "to_user_id": req.to_user_id, "conversation_id": conv})
    return req, iv


# ---- ratings -----------------------------------------------------------------------------------

def get_interview(db: Session, interview_id: str, user_id: str) -> Interview:
    iv = db.get(Interview, interview_id)
    if iv is None or user_id not in (iv.participant_ids or []):
        raise NotFound("interview not found")  # same answer for non-participants: no IDOR probe
    return iv


def rate(db: Session, interview_id: str, rater_id: str, good_fit: bool, note: str = "") -> FitRating:
    iv = get_interview(db, interview_id, rater_id)
    if iv.kind == "group":
        if rater_id == iv.newcomer_id:
            raise Forbidden("the newcomer does not rate the group here")
        other = iv.newcomer_id or ""
    else:
        other = next(p for p in iv.participant_ids if p != rater_id)
    row = db.execute(select(FitRating).where(FitRating.interview_id == iv.id, FitRating.rater_id == rater_id)).scalar_one_or_none()
    if row is None:
        row = FitRating(interview_id=iv.id, rater_id=rater_id, other_id=other, good_fit=good_fit, note=note)
        db.add(row)
    else:
        row.good_fit, row.note = good_fit, note
    db.flush()
    events.publish(db, "interview.rated", {"rater_id": rater_id, "other_id": other, "good_fit": good_fit})
    return row


def due_ratings(db: Session, now: datetime | None = None) -> int:
    """Job: remind participants who have not rated once an interview is past its due time. Returns reminders sent."""
    now = now or utcnow()
    sent = 0
    for iv in db.execute(select(Interview).where(Interview.status == "open", Interview.reminded.is_(False))).scalars().all():
        if _aware(iv.rate_due_at) > _aware(now):
            continue
        done = set(db.execute(select(FitRating.rater_id).where(FitRating.interview_id == iv.id)).scalars().all())
        for uid in iv.participant_ids or []:
            if uid in done or (iv.kind == "group" and uid == iv.newcomer_id):
                continue
            notify(db, uid, "interview_rating_due", "How did it go?", "Privately rate whether this was a good fit.",
                   {"interview_id": iv.id})
            sent += 1
        iv.reminded = True
    db.flush()
    return sent


# ---- group interviews --------------------------------------------------------------------------

def start_group_interview(db: Session, group_id: str, newcomer_id: str, admin_id: str) -> Interview:
    groups.require_group_admin(db, group_id, admin_id)
    if db.get(User, newcomer_id) is None:
        raise NotFound("user not found")
    if groups.is_member(db, group_id, newcomer_id):
        raise Conflict("already a member")
    members = groups.member_ids(db, group_id, humans_only=True)
    if any(_blocked(db, m, newcomer_id) for m in members):
        raise Forbidden("cannot interview this user")
    real = groups.get_group(db, group_id)
    ig = groups.create_group(db, f"Interview: {_name(db, newcomer_id)} / {real.name}"[:200], admin_id,
                             [*members, newcomer_id], kind="interview", meta={"for_group": group_id})
    iv_id = new_id()
    jitsi = _jitsi_url(iv_id)
    groups.post_to_group(db, ig.id, f"Welcome. This is a private interview channel.\nVideo call (Jitsi): {jitsi}", topic="interview")
    iv = Interview(id=iv_id, kind="group", group_id=group_id, interview_group_id=ig.id, newcomer_id=newcomer_id, jitsi_url=jitsi,
                   conversation_id=ig.zulip_channel_id, participant_ids=list(dict.fromkeys([*members, newcomer_id])),
                   rate_due_at=utcnow() + rating_delay())
    db.add(iv)
    db.flush()
    for uid in iv.participant_ids:
        notify(db, uid, "group_interview", "Group interview opened", "A private interview channel is ready.", {"interview_id": iv.id})
    return iv


def decide_group_interview(db: Session, interview_id: str, admin_id: str, admit: bool) -> Interview:
    iv = db.get(Interview, interview_id)
    if iv is None or iv.kind != "group" or not iv.group_id:
        raise NotFound("interview not found")
    groups.require_group_admin(db, iv.group_id, admin_id)
    if iv.decision:
        raise Conflict("already decided")
    iv.decision = "admitted" if admit else "declined"
    iv.status = "closed"
    if admit and iv.newcomer_id:
        groups.add_member(db, iv.group_id, iv.newcomer_id)
    if iv.newcomer_id:
        notify(db, iv.newcomer_id, "group_interview_decision",
               "You were admitted" if admit else "Interview result",
               "Welcome to the group." if admit else "The group has decided not to admit you at this time.",
               {"group_id": iv.group_id})
    return iv


def group_ratings_summary(db: Session, interview_id: str, admin_id: str) -> dict:
    """For group admins deciding: counts only, never who said what."""
    iv = db.get(Interview, interview_id)
    if iv is None or iv.kind != "group" or not iv.group_id:
        raise NotFound("interview not found")
    groups.require_group_admin(db, iv.group_id, admin_id)
    rows = db.execute(select(FitRating.good_fit).where(FitRating.interview_id == iv.id)).scalars().all()
    return {"yes": sum(1 for r in rows if r), "no": sum(1 for r in rows if not r)}


# ---- connections -------------------------------------------------------------------------------

def remove_connection(db: Session, a: str, b: str) -> bool:
    x, y = _pair(a, b)
    row = db.execute(select(Connection).where(Connection.user_a == x, Connection.user_b == y)).scalar_one_or_none()
    if row is None:
        return False
    db.delete(row)
    return True


def purge_pair(db: Session, a: str, b: str) -> None:
    remove_connection(db, a, b)
    for r in db.execute(select(ConnectRequest).where(ConnectRequest.status == "pending")).scalars().all():
        if {r.from_user_id, r.to_user_id} == {a, b}:
            r.status, r.responded_at = "withdrawn", utcnow()


def follow(db: Session, user_id: str, target_id: str) -> None:
    if not are_connected(db, user_id, target_id):
        raise Forbidden("you can only one-tap follow your connections")
    me, other = db.get(User, user_id), db.get(User, target_id)
    if not me or not other or not me.mastodon_account_id or not other.mastodon_account_id:
        raise BadRequest("feed account not ready yet")
    get_social_bridge().follow(me.mastodon_account_id, other.mastodon_account_id)


def purge_user(db: Session, user_id: str) -> None:
    # Account deletion erases the requests themselves (notes are personal data), not only pending ones.
    for r in db.execute(select(ConnectRequest).where(
            or_(ConnectRequest.from_user_id == user_id, ConnectRequest.to_user_id == user_id))).scalars().all():
        db.delete(r)
    for c in db.execute(select(Connection).where(or_(Connection.user_a == user_id, Connection.user_b == user_id))).scalars().all():
        db.delete(c)
    for rt in db.execute(select(FitRating).where(or_(FitRating.rater_id == user_id, FitRating.other_id == user_id))).scalars().all():
        db.delete(rt)


def export_user_data(db: Session, user_id: str) -> dict:
    reqs = db.execute(select(ConnectRequest).where(or_(ConnectRequest.from_user_id == user_id, ConnectRequest.to_user_id == user_id))).scalars().all()
    ratings = db.execute(select(FitRating).where(FitRating.rater_id == user_id)).scalars().all()
    return {
        "requests": [{"id": r.id, "from_user_id": r.from_user_id, "to_user_id": r.to_user_id, "note": r.note,
                      "status": r.status, "created_at": r.created_at.isoformat() if r.created_at else None} for r in reqs],
        "connections": connections_of(db, user_id),
        "my_ratings": [{"interview_id": r.interview_id, "other_id": r.other_id, "good_fit": r.good_fit, "note": r.note} for r in ratings],
    }
