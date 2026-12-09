"""Personal safety controls: mute, restrict, muted words, contact preferences, protective defaults for younger members.

None of these remove anyone's speech: they only change what the member who set them sees and who can reach them.
"""
from __future__ import annotations

import logging
import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.bridge import get_chat_bridge, get_social_bridge
from agora.core.errors import BadRequest, NotFound
from agora.core.ids import utcnow
from agora.core.models import User

from . import teen
from .models import Block, ContactPrefs, Mute, MutedWord, Restrict

log = logging.getLogger("agora.moderation.safety")

ALLOW = ("everyone", "fields", "groups", "nobody")
OUTSIDE = ("filter", "refuse")
DURATIONS: dict[str, timedelta | None] = {"1d": timedelta(days=1), "7d": timedelta(days=7), "30d": timedelta(days=30), "forever": None}
MAX_WORDS = 200
# Groups anyone can join by themselves do not count as "sharing a group" (else joining one would bypass the rule).
SELF_JOIN_KINDS = {"discuss"}
TEEN_MESSAGE = "This member only accepts requests from people they share a group with."


# ---------------------------------------------------------------- who is a younger member
def is_minor(db: Session, user_id: str) -> bool:
    """A member who passed the 13+ check but not the 18+ one. Uses account.api only; no age is stored or shown."""
    try:
        from agora.modules.account import api as account
    except ImportError:
        return False
    return bool(account.is_member(db, user_id) and not account.is_adult(db, user_id))


def share_group(db: Session, a: str, b: str) -> bool:
    from agora.core import groups

    mine = {g.id for g in groups.groups_of(db, a) if g.kind not in SELF_JOIN_KINDS}
    return bool(mine) and any(g.id in mine for g in groups.groups_of(db, b) if g.kind not in SELF_JOIN_KINDS)


def _connected(db: Session, a: str, b: str) -> bool:
    try:
        from agora.modules.requests import api as req

        return bool(req.are_connected(db, a, b))
    except Exception:  # noqa: BLE001 - requests module missing
        return False


def _share_field(db: Session, a: str, b: str) -> bool:
    try:
        from agora.modules.matching import api as m

        fa, fb = m.fields_of(db, a), m.fields_of(db, b)
        if fa and fb:
            return bool(fa & fb)
    except Exception:  # noqa: BLE001
        log.debug("matching unavailable")
    try:
        from agora.modules.profile import api as prof

        pa, pb = prof.get_profile(db, a) or {}, prof.get_profile(db, b) or {}
        return bool({f.lower() for f in pa.get("fields") or []} & {f.lower() for f in pb.get("fields") or []})
    except Exception:  # noqa: BLE001
        return False


def teen_pair_allowed(db: Session, a: str, b: str) -> bool:
    """False when exactly one of a, b is a younger member and they are neither connected nor in a group the younger
    member chose (moderation/teen.py: the one place this rule lives; audit N2)."""
    minor_a, minor_b = is_minor(db, a), is_minor(db, b)
    if minor_a == minor_b:
        return True
    adult, minor = (b, a) if minor_a else (a, b)
    return _connected(db, adult, minor) or teen.chosen_shared_group(db, adult, minor)


def may_reach(db: Session, a: str, b: str) -> bool:
    """One answer for every path that creates contact or a shared space between two people: no block either way and
    the rule for younger members holds. Connect requests add contact preferences on top (`can_request`)."""
    if a == b:
        return True
    from . import service

    return not service.is_blocked(db, a, b) and teen_pair_allowed(db, a, b)


# ---------------------------------------------------------------- mutes and restricts
def _users(db: Session, me: str, other: str) -> tuple[User, User]:
    if me == other:
        raise BadRequest("you cannot do this to yourself")
    a, b = db.get(User, me), db.get(User, other)
    if a is None or b is None:
        raise NotFound("user not found")
    return a, b


def _blocked_by(db: Session, me: str, other: str) -> bool:
    return db.execute(select(Block.id).where(Block.blocker_id == me, Block.blocked_id == other)).first() is not None


def muted_ids(db: Session, user_id: str) -> set[str]:
    return set(db.execute(select(Mute.muted_id).where(Mute.muter_id == user_id)).scalars())


def is_muted(db: Session, me: str, other: str) -> bool:
    return db.execute(select(Mute.id).where(Mute.muter_id == me, Mute.muted_id == other)).first() is not None


def mutes_by(db: Session, user_id: str) -> list[Mute]:
    return list(db.execute(select(Mute).where(Mute.muter_id == user_id).order_by(Mute.created_at)).scalars())


def mute(db: Session, me: str, other: str) -> Mute:
    a, b = _users(db, me, other)
    row = db.execute(select(Mute).where(Mute.muter_id == me, Mute.muted_id == other)).scalar_one_or_none()
    if row is None:
        row = Mute(muter_id=me, muted_id=other)
        db.add(row)
        db.flush()
        _bridge_mute(a, b, True, keep_chat=False)
        events.publish(db, "moderation.muted", {"muter_id": me, "muted_id": other})
    return row


def unmute(db: Session, me: str, other: str) -> bool:
    row = db.execute(select(Mute).where(Mute.muter_id == me, Mute.muted_id == other)).scalar_one_or_none()
    if row is None:
        return False
    db.delete(row)
    db.flush()
    a, b = db.get(User, me), db.get(User, other)
    if a and b:
        _bridge_mute(a, b, False, keep_chat=_blocked_by(db, me, other))  # a block keeps the chat mute
    events.publish(db, "moderation.unmuted", {"muter_id": me, "muted_id": other})
    return True


def _bridge_mute(me: User, other: User, on: bool, keep_chat: bool) -> None:
    """Mirror to chat (set_muted) and to the feed (optional social mute/unmute). Failures never undo the Agora mute."""
    try:
        if me.zulip_user_id and other.zulip_user_id and not keep_chat:
            get_chat_bridge().set_muted(me.zulip_user_id, other.zulip_user_id, on)
    except Exception:
        log.exception("chat mute failed")
    try:
        if me.mastodon_account_id and other.mastodon_account_id:
            fn = getattr(get_social_bridge(), "mute" if on else "unmute", None)
            if fn is not None:
                fn(me.mastodon_account_id, other.mastodon_account_id)
    except Exception:
        log.exception("feed mute failed")


def restricted_ids(db: Session, user_id: str) -> set[str]:
    return set(db.execute(select(Restrict.restricted_id).where(Restrict.restricter_id == user_id)).scalars())


def restricts_by(db: Session, user_id: str) -> list[Restrict]:
    return list(db.execute(select(Restrict).where(Restrict.restricter_id == user_id).order_by(Restrict.created_at)).scalars())


def restrict(db: Session, me: str, other: str) -> Restrict:
    _users(db, me, other)
    row = db.execute(select(Restrict).where(Restrict.restricter_id == me, Restrict.restricted_id == other)).scalar_one_or_none()
    if row is None:
        row = Restrict(restricter_id=me, restricted_id=other)
        db.add(row)
        db.flush()  # no event and no notification: the restricted person is never told
    return row


def unrestrict(db: Session, me: str, other: str) -> bool:
    row = db.execute(select(Restrict).where(Restrict.restricter_id == me, Restrict.restricted_id == other)).scalar_one_or_none()
    if row is None:
        return False
    db.delete(row)
    db.flush()
    return True


# ---------------------------------------------------------------- muted words
def _aware(dt: datetime | None) -> datetime | None:
    return dt.replace(tzinfo=UTC) if dt is not None and dt.tzinfo is None else dt


def _active_words(db: Session, user_id: str) -> list[MutedWord]:
    now = _aware(utcnow())
    rows = db.execute(select(MutedWord).where(MutedWord.user_id == user_id).order_by(MutedWord.created_at)).scalars().all()
    return [w for w in rows if w.expires_at is None or _aware(w.expires_at) > now]


def muted_word_rows(db: Session, user_id: str) -> list[MutedWord]:
    db.execute(delete(MutedWord).where(MutedWord.user_id == user_id, MutedWord.expires_at.is_not(None),
                                       MutedWord.expires_at <= utcnow()))
    return _active_words(db, user_id)


def muted_words(db: Session, user_id: str) -> list[str]:
    return [w.phrase for w in _active_words(db, user_id)]


def text_is_muted(words: list[str], text: str) -> bool:
    """Case-insensitive whole-word (or whole-phrase) match."""
    low = (text or "").lower()
    return any(re.search(r"(?<!\w)" + re.escape(w) + r"(?!\w)", low) for w in words if w)


def add_muted_word(db: Session, user_id: str, phrase: str, duration: str = "forever") -> MutedWord:
    phrase = " ".join((phrase or "").split()).lower()[:100]
    if not phrase:
        raise BadRequest("enter a word or phrase")
    if duration not in DURATIONS:
        raise BadRequest("duration must be one of " + ", ".join(DURATIONS))
    delta = DURATIONS[duration]
    expires = utcnow() + delta if delta else None
    row = db.execute(select(MutedWord).where(MutedWord.user_id == user_id, MutedWord.phrase == phrase)).scalar_one_or_none()
    if row is None:
        if len(muted_word_rows(db, user_id)) >= MAX_WORDS:
            raise BadRequest(f"you can mute up to {MAX_WORDS} words")
        row = MutedWord(user_id=user_id, phrase=phrase)
        db.add(row)
    row.expires_at = expires
    db.flush()
    push_filters(db, user_id)
    return row


def remove_muted_word(db: Session, user_id: str, word_id: str) -> bool:
    row = db.get(MutedWord, word_id)
    if row is None or row.user_id != user_id:
        return False
    db.delete(row)
    db.flush()
    push_filters(db, user_id)
    return True


def push_filters(db: Session, user_id: str) -> None:
    """Send the member's muted words to the feed engine (optional `set_filters`), for clients reading it directly."""
    user = db.get(User, user_id)
    if user is None or not user.mastodon_account_id:
        return
    fn = getattr(get_social_bridge(), "set_filters", None)
    if fn is None:
        return
    now = _aware(utcnow())
    words = [{"phrase": w.phrase, "expires_in": int((_aware(w.expires_at) - now).total_seconds()) if w.expires_at else None}
             for w in _active_words(db, user_id)]
    try:
        fn(user.mastodon_account_id, words)
    except Exception:
        log.exception("feed filters push failed")


# ---------------------------------------------------------------- contact preferences
def contact_prefs(db: Session, user_id: str) -> dict:
    row = db.execute(select(ContactPrefs).where(ContactPrefs.user_id == user_id)).scalar_one_or_none()
    minor = is_minor(db, user_id)
    allow = row.allow if row else ("groups" if minor else "everyone")
    return {"allow": allow, "outside": row.outside if row else "filter", "limited": minor}


def set_contact_prefs(db: Session, user_id: str, allow: str, outside: str) -> dict:
    if allow not in ALLOW or outside not in OUTSIDE:
        raise BadRequest("allow must be one of " + ", ".join(ALLOW) + "; outside one of " + ", ".join(OUTSIDE))
    row = db.execute(select(ContactPrefs).where(ContactPrefs.user_id == user_id)).scalar_one_or_none()
    if row is None:
        row = ContactPrefs(user_id=user_id)
        db.add(row)
    row.allow, row.outside = allow, outside
    db.flush()
    return contact_prefs(db, user_id)


def can_request(db: Session, sender: str, target: str) -> tuple[bool, str]:
    """May `sender` send `target` a connect request, and where does it go.

    (False, "blocked" | "teen_protection" | "not_accepting") = refuse; (True, "filtered") = deliver silently to the
    filtered folder; (True, "ok") = normal inbox. A younger member's limit on other people (share a group or be
    connected) cannot be widened by their own preferences.
    """
    from . import service

    if service.is_blocked(db, sender, target):
        return False, "blocked"
    if is_minor(db, target) and not is_minor(db, sender) and not teen_pair_allowed(db, sender, target):
        return False, "teen_protection"  # a younger member may still send requests to adults themselves
    prefs = contact_prefs(db, target)
    allow = prefs["allow"]
    inside = (allow == "everyone" or (allow == "groups" and share_group(db, sender, target))
              or (allow == "fields" and _share_field(db, sender, target)))
    if not inside:
        return (True, "filtered") if prefs["outside"] == "filter" else (False, "not_accepting")
    if sender in restricted_ids(db, target):
        return True, "filtered"
    return True, "ok"


def erase_user(db: Session, user_id: str) -> None:
    db.execute(delete(Mute).where(or_(Mute.muter_id == user_id, Mute.muted_id == user_id)))
    db.execute(delete(Restrict).where(or_(Restrict.restricter_id == user_id, Restrict.restricted_id == user_id)))
    db.execute(delete(MutedWord).where(MutedWord.user_id == user_id))
    db.execute(delete(ContactPrefs).where(ContactPrefs.user_id == user_id))


def export_user_data(db: Session, user_id: str) -> dict:
    return {
        "mutes": [m.muted_id for m in mutes_by(db, user_id)],
        "restricts": [r.restricted_id for r in restricts_by(db, user_id)],
        "muted_words": [{"phrase": w.phrase, "expires_at": w.expires_at.isoformat() if w.expires_at else None}
                        for w in _active_words(db, user_id)],
        "contact_prefs": contact_prefs(db, user_id),
    }
