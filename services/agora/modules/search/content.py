"""Posts, papers and the viewer's own chat messages."""
from __future__ import annotations

from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from agora.core.bridge import get_chat_bridge, get_social_bridge
from agora.core.models import Group, User

from .deps import Unavailable, blocked, lazy, log, teen_hidden, users_by
from .text import contains, like_pattern, plain, result, snippet, title_score

CANDIDATES = 200
MAX_WORDS = 8
__all__ = ["Unavailable", "search_messages", "search_papers", "search_posts"]


# ---------------------------------------------------------------- posts
def _bridge_statuses(q: str, limit: int, account_id: str | None) -> list[dict[str, Any]]:
    fn = getattr(get_social_bridge(), "search_statuses", None)
    if fn is None:
        return []
    try:
        return list(fn(q, limit, account_id=account_id))
    except Exception:  # noqa: BLE001 - the feed engine being down must not break search
        log.warning("search: feed engine search failed")
        return []


def _indexed_statuses(db: Session, q: str, viewer_id: str) -> list[dict[str, Any]]:
    models = lazy("feed.models")
    post = getattr(models, "FeedPost", None) if models else None
    if post is None:
        return []
    # Every word of the query, in any order ("drought hubs" finds "Drought shifts mycorrhizal hubs").
    words = q.split()[:MAX_WORDS] or [q]
    text_ok = [func.lower(post.text).like(like_pattern(w).lower(), escape="\\") for w in words]
    rows = db.execute(select(post).where(*text_ok, or_(post.visibility == "public", post.user_id == viewer_id))
                      .order_by(post.posted_at.desc()).limit(CANDIDATES)).scalars().all()
    return [{"id": p.status_id, "account_id": p.account_id, "user_id": p.user_id, "text": p.text,
             "visibility": p.visibility} for p in rows]


def search_posts(db: Session, viewer: User, q: str, limit: int) -> list[dict[str, Any]]:
    mine = viewer.mastodon_account_id
    found: dict[str, dict[str, Any]] = {}
    for s in _bridge_statuses(q, limit, mine) + _indexed_statuses(db, q, viewer.id):
        # Fail closed: a status without an explicit "public" visibility is only shown to its own author.
        if s.get("visibility") == "public" or (mine and s.get("account_id") == mine) or s.get("user_id") == viewer.id:
            found.setdefault(str(s["id"]), s)
    by_account = users_by(db, User.mastodon_account_id, {s.get("account_id") or "" for s in found.values()})
    by_id = users_by(db, User.id, {s.get("user_id") or "" for s in found.values()})
    hidden = blocked(db, viewer.id, strict=True)
    authors = {sid: by_account.get(s.get("account_id") or "") or by_id.get(s.get("user_id") or "")
               for sid, s in found.items()}
    # Teen rule: a younger member's posts are not a way for an adult stranger to find them (people search hides them too).
    hidden |= teen_hidden(db, viewer.id, {a.id for a in authors.values() if a is not None and a.id not in hidden})
    out = []
    for sid, s in found.items():
        author = authors[sid]
        if author is not None and (author.id in hidden or author.status != "active"):
            continue
        name = author.display_name if author is not None and author.display_name else "a member"
        score = 0.7 if contains(s.get("text"), q) else 0.6 if all(contains(s.get("text"), w) for w in q.split()) else 0.5
        out.append(result("posts", sid, f"Post by {name}", snippet(s.get("text"), q), f"/home?status={sid}", score))
    return out[:limit]


# ---------------------------------------------------------------- papers
def _paper_key(w: Any) -> str:
    return (w.doi or "").lower().strip() or plain(w.title).lower()


def search_papers(db: Session, viewer_id: str, q: str, limit: int) -> list[dict[str, Any]]:
    """Bibliographic records imported by members (public data). Never says which member holds a paper."""
    models = lazy("integrations.models")
    work = getattr(models, "IntegrationWork", None) if models else None
    if work is None:
        raise Unavailable("Paper search is not available yet.")
    pat = like_pattern(q).lower()
    rows = db.execute(select(work).where(or_(func.lower(work.title).like(pat, escape="\\"),
                                             func.lower(work.abstract).like(pat, escape="\\")))
                      .limit(CANDIDATES)).scalars().all()
    owners = users_by(db, User.id, {w.user_id for w in rows})
    hidden = blocked(db, viewer_id, strict=True)
    papers: dict[str, dict[str, Any]] = {}
    for w in rows:
        owner = owners.get(w.user_id)
        if w.user_id in hidden or owner is None or owner.status != "active":
            continue
        key = _paper_key(w)
        prev = papers.get(key)
        if prev is not None:
            prev["mine"] = prev["mine"] or w.user_id == viewer_id
            continue
        score = title_score(w.title, q) or 0.5
        lead = f"{w.year} · " if w.year else ""
        url = f"https://doi.org/{w.doi}" if w.doi else (w.url or "")
        papers[key] = result("papers", w.doi or w.id, w.title or "Untitled", lead + snippet(w.abstract or w.title, q),
                             url, score, year=w.year, doi=w.doi, mine=w.user_id == viewer_id)
    out = sorted(papers.values(), key=lambda r: -r["score"])
    return out[:limit]


# ---------------------------------------------------------------- messages
def search_messages(db: Session, viewer: User, q: str, limit: int) -> list[dict[str, Any]]:
    """Only the viewer's own chats, searched as the viewer's chat user. Never anyone else's."""
    fn = getattr(get_chat_bridge(), "search_messages", None)
    if fn is None:
        raise Unavailable("Chat search is not available yet.")
    if not viewer.zulip_user_id:
        raise Unavailable("Your chat is not set up yet.")
    try:
        msgs = list(fn(viewer.zulip_user_id, q, limit))
    except Exception as exc:
        log.warning("search: chat search failed")
        raise Unavailable("Chat search is not working right now. Try again later.") from exc
    senders = users_by(db, User.zulip_user_id, {str(m.get("sender_id") or "") for m in msgs})
    groups = {g.zulip_channel_id: g for g in db.execute(select(Group).where(Group.zulip_channel_id.in_(
        {str(m.get("conversation_id") or "") for m in msgs}))).scalars()} if msgs else {}
    hidden = blocked(db, viewer.id, strict=True)
    out = []
    for m in msgs:
        sender = senders.get(str(m.get("sender_id") or ""))
        if sender is not None and sender.id in hidden:
            continue
        group = groups.get(str(m.get("conversation_id") or ""))
        where = group.name if group is not None else "Direct message"
        who = sender.display_name if sender is not None else (m.get("sender_name") or "")
        title = f"{where} · {who}" if who else where
        url = f"/chats/{group.id}" if group is not None else "/chats"
        score = 0.6 if contains(m.get("content"), q) else 0.4
        out.append(result("messages", str(m["id"]), title, snippet(m.get("content"), q), url, score))
    return out[:limit]
