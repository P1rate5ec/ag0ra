"""Home interactions on top of the feed engine: reply, like, repost, bookmark, delete, thread view, photo posts and
audience (visibility) controls.

Every action runs with the member's OWN engine token, so the engine itself enforces who may see what. On top of that,
Agora adds its own rules, and these fail closed: a block in either direction hides the post (404, never "blocked"),
the teen-pair rule stops replies between a teen and an unconnected adult, replies can never widen a thread's
audience, and only public or quiet-public posts can be reposted.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.bridge import get_social_bridge
from agora.core.errors import BadRequest, Forbidden, NotFound
from agora.core.ids import utcnow
from agora.core.models import User

from . import service
from .models import FeedPost, FeedSignal

# Narrowest last. "direct" = only the people mentioned in the post.
AUDIENCES = ("public", "unlisted", "private", "direct")
REPOSTABLE = ("public", "unlisted")
MAX_TEXT, MAX_CW, MAX_MEDIA = 500, 200, 4


# ---- fail-closed safety helpers (ImportError = the module is not installed; any other error propagates as a 500)
def _blocked_either(db: Session, a: str, b: str) -> bool:
    try:
        from agora.modules.moderation.api import is_blocked
    except ImportError:
        return False
    return bool(is_blocked(db, a, b))


def _hidden_for(db: Session, viewer_id: str) -> set[str]:
    try:
        from agora.modules.moderation.api import blocked_ids, muted_ids
    except ImportError:
        return set()
    return set(blocked_ids(db, viewer_id)) | set(muted_ids(db, viewer_id))


def _teen_ok(db: Session, a: str, b: str) -> bool:
    try:
        from agora.modules.moderation.api import teen_pair_allowed
    except ImportError:
        return True
    return bool(teen_pair_allowed(db, a, b))


def _check_text(*texts: str) -> None:
    try:
        from agora.modules.moderation.api import check_text
    except ImportError:
        return
    for t in texts:
        if t:
            ok, reasons = check_text(t)
            if not ok:
                raise BadRequest("text not allowed: " + ", ".join(reasons))


def _rate(db: Session, user_id: str, action: str, limit: int, per_seconds: int) -> None:
    try:
        from agora.modules.moderation.api import allow_action
    except ImportError:
        return
    if not allow_action(db, user_id, action, limit, per_seconds):
        raise BadRequest("slow down: too many actions in a short time, try again later")


# ---- engine access
def _bridge(method: str) -> Any:
    b = get_social_bridge()
    if not callable(getattr(b, method, None)):
        raise BadRequest("the feed does not support this yet")
    return b


def _engine(fn: Any, *a: Any, **k: Any) -> Any:
    """Call the engine and turn its refusals into Agora errors (never echoing engine names or internals)."""
    try:
        return fn(*a, **k)
    except ValueError as exc:  # the fake engine
        raise NotFound("post not found") if "not found" in str(exc) else BadRequest(str(exc)) from exc
    except Exception as exc:
        status = getattr(exc, "status", None)
        if status in (404, 410):
            raise NotFound("post not found") from exc
        if status == 403:
            raise Forbidden("not allowed") from exc
        if status == 422:
            raise BadRequest(getattr(exc, "detail", "") or "the feed refused this") from exc
        raise


def _acct(viewer: User) -> str:
    return service.require_account(viewer)


def _visible_status(db: Session, viewer: User, status_id: str) -> dict[str, Any]:
    """The status as this member sees it, or 404 if they can't see it, either side blocked the other, or the author
    is banned or deleted."""
    s = _engine(_bridge("status_as").status_as, _acct(viewer), status_id)
    if not s:
        raise NotFound("post not found")
    author = service.user_for_account(db, str(s.get("account_id")))
    if author is not None and (author.status in ("banned", "deleted") or _blocked_either(db, viewer.id, author.id)):
        raise NotFound("post not found")
    s["_author"] = author
    return s


# ---- list decoration
def decorate(db: Session, viewer: User, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Fill in this member's own liked/reposted/bookmarked state where the list was read without their token,
    mark their own posts, name who reposted, and drop reposts made by people they blocked or muted."""
    if not items:
        return items
    acct = _acct(viewer)
    bridge = get_social_bridge()
    missing = [str(i["id"]) for i in items if i.get("favourited") is None]
    if missing and callable(getattr(bridge, "statuses_as", None)):
        fresh = {str(s["id"]): s for s in _engine(bridge.statuses_as, acct, missing)}
        for i in items:
            f = fresh.get(str(i["id"]))
            if f:
                for k in ("favourited", "reblogged", "bookmarked", "favourites", "reblogs", "replies", "media",
                          "spoiler_text", "sensitive", "visibility", "in_reply_to_id"):
                    if k in f:
                        i[k] = f[k]
    boosters = {i["boosted_by_account_id"] for i in items if i.get("boosted_by_account_id")}
    users = {u.mastodon_account_id: u for u in db.execute(
        select(User).where(User.mastodon_account_id.in_(boosters))).scalars().all()} if boosters else {}
    hidden = _hidden_for(db, viewer.id) if boosters else set()
    out = []
    for i in items:
        b = i.get("boosted_by_account_id")
        if b:
            u = users.get(b)
            if u is not None and (u.id in hidden or u.status in ("banned", "deleted")):
                continue
            i["boosted_by"] = {"user_id": u.id, "display_name": u.display_name} if u else None
        i["mine"] = str(i.get("account_id")) == acct
        i["media"] = [m for m in i.get("media") or [] if str(m.get("url", "")).startswith(("https://", "http://"))]
        for k in ("favourited", "reblogged", "bookmarked"):
            i[k] = bool(i.get(k))
        i.setdefault("visibility", "public")
        i.setdefault("spoiler_text", "")
        out.append(i)
    return out


# ---- actions
def _publish_status(db: Session, viewer: User, sid: str, text: str, visibility: str, in_reply_to: str | None) -> None:
    events.publish(db, "feed.status", {
        "event": "status.created", "status_id": sid, "account_id": viewer.mastodon_account_id, "user_id": viewer.id,
        "text": text, "url": None, "visibility": visibility, "in_reply_to_id": in_reply_to, "created_at": utcnow().isoformat()})


def compose(db: Session, viewer: User, text: str, visibility: str = "public", media_ids: list[str] | None = None,
            spoiler_text: str = "", sensitive: bool = False, in_reply_to: str | None = None) -> dict[str, Any]:
    text, spoiler_text, media_ids = (text or "").strip(), (spoiler_text or "").strip(), list(media_ids or [])
    if not text and not media_ids:
        raise BadRequest("write something or attach a photo")
    if len(text) > MAX_TEXT:
        raise BadRequest(f"a post can be at most {MAX_TEXT} characters")
    if len(spoiler_text) > MAX_CW:
        raise BadRequest(f"a content warning can be at most {MAX_CW} characters")
    if len(media_ids) > MAX_MEDIA:
        raise BadRequest(f"at most {MAX_MEDIA} photos per post")
    if visibility not in AUDIENCES:
        raise BadRequest("bad audience")
    _check_text(text, spoiler_text)
    # Review safety #1: an @mention never reaches a younger member the author may not contact (posts and replies alike).
    text = service._safe_mentions(db, viewer, text)
    acct = _acct(viewer)
    if in_reply_to:
        parent = _visible_status(db, viewer, in_reply_to)
        author = parent.pop("_author")
        if author is not None and author.id != viewer.id and not _teen_ok(db, viewer.id, author.id):
            raise Forbidden("you can't reply to this post")
        # A reply never reaches further than the post it answers (a followers-only thread stays followers-only).
        visibility = AUDIENCES[max(AUDIENCES.index(visibility), AUDIENCES.index(parent.get("visibility") or "public"))]
        _rate(db, viewer.id, "feed.reply", 60, 3600)
    else:
        _rate(db, viewer.id, "feed.post", 60, 3600)
    sid = _engine(_bridge("post_rich").post_rich, acct, text, visibility, in_reply_to, media_ids, spoiler_text, sensitive)
    _publish_status(db, viewer, sid, text, visibility, in_reply_to)
    events.publish(db, "feed.replied" if in_reply_to else "feed.posted",
                   {"user_id": viewer.id, "status_id": sid, **({"in_reply_to": in_reply_to} if in_reply_to else {})})
    return {"status_id": sid, "visibility": visibility, "in_reply_to": in_reply_to, "status": _created(db, viewer, sid)}


def _created(db: Session, viewer: User, sid: str) -> dict[str, Any] | None:
    """The new post as its author sees it, so the app can show it at once: the engine adds a post to timelines in a
    background job, so a timeline read straight after posting can miss it. None if the read fails (the post exists)."""
    try:
        s = _bridge("status_as").status_as(_acct(viewer), sid)
    except Exception:  # noqa: BLE001 - best effort only: posting already succeeded
        return None
    if not s:
        return None
    out = decorate(db, viewer, service.enrich(db, [s], viewer.id))
    return out[0] if out else None


def _state(s: dict[str, Any]) -> dict[str, Any]:
    return {"status_id": str(s["id"]), "favourited": bool(s.get("favourited")), "reblogged": bool(s.get("reblogged")),
            "bookmarked": bool(s.get("bookmarked")), "favourites": s.get("favourites", 0), "reblogs": s.get("reblogs", 0),
            "replies": s.get("replies", 0)}


def like(db: Session, viewer: User, status_id: str, on: bool) -> dict[str, Any]:
    seen = None
    if on:
        seen = _visible_status(db, viewer, status_id)
        _rate(db, viewer.id, "feed.react", 600, 3600)
    out = _state(_engine(_bridge("favourite").favourite, _acct(viewer), status_id, on))
    _for_you_activity(db, viewer, status_id, "liked", on, seen)
    return out


def repost(db: Session, viewer: User, status_id: str, on: bool, visibility: str = "public") -> dict[str, Any]:
    if visibility not in REPOSTABLE + ("private",):
        raise BadRequest("bad audience")
    if on:
        s = _visible_status(db, viewer, status_id)
        if s.get("visibility") not in REPOSTABLE:
            raise BadRequest("only public posts can be reposted")
        _rate(db, viewer.id, "feed.react", 600, 3600)
    return _state(_engine(_bridge("reblog").reblog, _acct(viewer), status_id, on, visibility))


def bookmark(db: Session, viewer: User, status_id: str, on: bool) -> dict[str, Any]:
    """Bookmarks are private: only the member sees them, and the author is not told."""
    seen = None
    if on:
        seen = _visible_status(db, viewer, status_id)
    out = _state(_engine(_bridge("bookmark").bookmark, _acct(viewer), status_id, on))
    _for_you_activity(db, viewer, status_id, "saved", on, seen)
    return out


def _for_you_activity(db: Session, viewer: User, status_id: str, kind: str, on: bool, status: dict[str, Any] | None) -> None:
    """Tell For you, which keeps it only if the member opted in to learning from likes and saves (foryou/feedback.py)."""
    from .foryou import feedback

    feedback.on_activity(db, viewer, status_id, kind, on, status)


def delete_post(db: Session, viewer: User, status_id: str) -> None:
    s = _engine(_bridge("status_as").status_as, _acct(viewer), status_id)
    if not s:
        raise NotFound("post not found")
    if str(s.get("account_id")) != _acct(viewer):
        raise Forbidden("you can only delete your own posts")
    _engine(get_social_bridge().delete_status, status_id, _acct(viewer))
    db.execute(delete(FeedPost).where(FeedPost.status_id == status_id))
    db.execute(delete(FeedSignal).where(FeedSignal.status_id == status_id))  # other members' feedback on it
    db.flush()
    events.publish(db, "feed.deleted", {"user_id": viewer.id, "status_id": status_id})


def upload_photo(db: Session, viewer: User, data: bytes, alt: str) -> dict[str, Any]:
    from . import media

    _check_text(alt)
    _rate(db, viewer.id, "feed.media", 60, 3600)
    return _engine(media.upload, _bridge("upload_media"), _acct(viewer), data, alt)


# ---- reads
def thread(db: Session, viewer: User, status_id: str) -> dict[str, Any]:
    s = _visible_status(db, viewer, status_id)
    s.pop("_author", None)
    ctx = _engine(_bridge("context").context, _acct(viewer), status_id) or {}
    main = decorate(db, viewer, service.enrich(db, [s], viewer.id))
    if not main:
        raise NotFound("post not found")
    return {"status": main[0],
            "ancestors": decorate(db, viewer, service.enrich(db, ctx.get("ancestors") or [], viewer.id)),
            "descendants": decorate(db, viewer, service.enrich(db, ctx.get("descendants") or [], viewer.id))}


def bookmarks(db: Session, viewer: User, limit: int = 40, max_id: str | None = None) -> list[dict[str, Any]]:
    items = _engine(_bridge("bookmarks").bookmarks, _acct(viewer), limit, max_id)
    return decorate(db, viewer, service.enrich(db, items, viewer.id))
