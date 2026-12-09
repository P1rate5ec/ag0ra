"""Mentions of younger members (independent review, safety #1).

The feed engine notifies anyone who is @mentioned. Follows are gated by the teen rule (service.follow), but a public
post that @mentions a 13-17 member would still reach them. Before Agora posts on a member's behalf, every mention that
resolves to an Agora member the author may not reach (teen rule, or a block) is defused: its "@" becomes the
full-width "＠", which the engine does not treat as a mention, so no notification and no link. Nothing tells the author
which mentions were defused (that would reveal who is a younger member).

Fail closed: when the engine lookup is unavailable or fails, every mention is defused (the post still goes out).
When no younger member has a feed account, nothing needs checking and the text is left alone.
"""
from __future__ import annotations

import logging
import re
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.bridge import get_social_bridge
from agora.core.models import User

log = logging.getLogger(__name__)

# Close to the engine's own mention pattern: "@name" or "@name@domain", not inside a word, URL or e-mail address.
MENTION = re.compile(r"(?<![\w/@.=])@([A-Za-z0-9_](?:[A-Za-z0-9_.-]*[A-Za-z0-9_])?)(?:@[\w.-]+\w)?")
SAFE_AT = "＠"


def _minors_with_feed(db: Session) -> bool:
    return db.execute(select(User.id).where(
        User.mastodon_account_id.is_not(None), User.is_agent.is_(False), User.age_checked.is_(True),
        User.adult_confirmed.is_(False)).limit(1)).first() is not None


def guard_mentions(db: Session, author: User, text: str, may_reach: Callable[[str, str], bool]) -> str:
    """`text` with every mention of a member `author` may not reach defused. `may_reach(a, b)` is the caller's
    fail-closed pair check (teen rule and blocks)."""
    names = {m.group(1).lower() for m in MENTION.finditer(text)}
    if not names or not _minors_with_feed(db):
        return text
    finder = getattr(get_social_bridge(), "find_accounts", None)
    unsafe: set[str] = set()
    for name in names:
        try:
            if finder is None:
                raise LookupError("no account lookup")
            ids = [str(a["id"]) for a in finder(username=name)]
        except Exception:  # noqa: BLE001 - unknown means unsafe
            log.warning("safety_check_failed check=mention_lookup")
            unsafe.add(name)
            continue
        for acct in ids:
            other = db.execute(select(User).where(User.mastodon_account_id == acct)).scalars().first()
            if other is not None and other.id != author.id and not may_reach(author.id, other.id):
                unsafe.add(name)
    if not unsafe:
        return text
    return MENTION.sub(lambda m: SAFE_AT + m.group(0)[1:] if m.group(1).lower() in unsafe else m.group(0), text)
