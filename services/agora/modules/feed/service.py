"""Feed logic on top of Mastodon (through the social bridge)."""
from __future__ import annotations

import importlib
import logging
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.bridge import get_social_bridge
from agora.core.config import get_settings
from agora.core.embeddings import embed_one
from agora.core.errors import BadRequest, Forbidden, NotFound
from agora.core.groups import add_member, create_group, is_member, post_to_group
from agora.core.ids import utcnow
from agora.core.models import Group, User

from . import ranking
from .models import FeedDiscussion, FeedPost

log = logging.getLogger(__name__)


def _moderation_api() -> Any | None:
    """The moderation api, or None only when the module is not installed outside production (the explicitly
    supported no-moderation development mode). Any other failure raises: safety checks fail closed (Kimi H5)."""
    try:
        moderation_api = importlib.import_module("agora.modules.moderation.api")
    except ImportError as exc:
        if (isinstance(exc, ModuleNotFoundError) and (exc.name or "").startswith("agora.modules.moderation")
                and not get_settings().is_production):
            return None
        log.warning("safety_check_failed check=moderation_import", exc_info=True)
        raise _safety_unavailable() from exc
    return moderation_api


def _safety_unavailable() -> HTTPException:
    return HTTPException(status_code=503, detail="safety checks are unavailable; try again later")


def _blocked(db: Session, user_id: str) -> set[str]:
    """Everyone `user_id` blocked or is blocked by. Fails the request (503) when that cannot be established."""
    mod = _moderation_api()
    if mod is None:
        return set()
    try:
        return set(mod.blocked_ids(db, user_id))
    except Exception as exc:
        log.warning("safety_check_failed check=blocked_ids", exc_info=True)
        raise _safety_unavailable() from exc


def _is_blocked(db: Session, a: str, b: str) -> bool:
    """True when either blocked the other, and also when that cannot be established (fail closed)."""
    try:
        mod = _moderation_api()
        return bool(mod.is_blocked(db, a, b)) if mod is not None else False
    except Exception:
        log.warning("safety_check_failed check=is_blocked", exc_info=True)
        return True


def _muted(db: Session, user_id: str) -> set[str]:
    try:
        from agora.modules.moderation.api import muted_ids

        return set(muted_ids(db, user_id))
    except Exception:  # noqa: BLE001 - module missing: nothing muted
        return set()


def _muted_words(db: Session, user_id: str) -> tuple[list[str], Any]:
    try:
        from agora.modules.moderation.api import muted_words, text_is_muted

        return list(muted_words(db, user_id)), text_is_muted
    except Exception:  # noqa: BLE001
        return [], None


def _teen_ok(db: Session, a: str, b: str) -> bool:
    """Teen/adult pair policy. Uncertain (check failed) means no: never introduce an uncertain pair."""
    try:
        mod = _moderation_api()
        return bool(mod.teen_pair_allowed(db, a, b)) if mod is not None else True
    except Exception:
        log.warning("safety_check_failed check=teen_pair", exc_info=True)
        return False


AUTHOR_PROFILE_FIELDS = ("career_stage", "fields")  # the only profile fields a feed author card may carry


def _display(db: Session, user: User, viewer_id: str | None = None) -> dict[str, Any]:
    """Author card for `viewer_id`: only what that viewer may see of the author's profile (Kimi H4). With no viewer,
    or when visibility cannot be established, only the account name members already see elsewhere."""
    out: dict[str, Any] = {"user_id": user.id, "display_name": user.display_name}
    if not viewer_id:
        return out
    try:
        from agora.modules.profile.api import visible_profile

        p = visible_profile(db, user.id, viewer_id)
    except Exception:
        log.warning("safety_check_failed check=visible_profile", exc_info=True)
        return out
    if p:
        out["display_name"] = p.get("display_name") or user.display_name
        out.update({f: p[f] for f in AUTHOR_PROFILE_FIELDS if f in p})
    return out


def user_for_account(db: Session, account_id: str) -> User | None:
    return db.execute(select(User).where(User.mastodon_account_id == account_id)).scalars().first()


def require_account(user: User | None) -> str:
    if user is None or not user.mastodon_account_id:
        raise BadRequest("connect your feed first (Settings > Connect your feed)")
    return user.mastodon_account_id


def enrich(db: Session, statuses: list[dict[str, Any]], viewer_id: str) -> list[dict[str, Any]]:
    """Add the Agora author and the discuss group (if any) to Mastodon statuses; drop blocked and muted authors and
    posts with the viewer's muted words (only for this viewer: nothing is removed for anyone else)."""
    blocked = _blocked(db, viewer_id) | _muted(db, viewer_id)
    words, matches = _muted_words(db, viewer_id)
    accounts = {s.get("account_id") for s in statuses}
    users = {u.mastodon_account_id: u for u in db.execute(
        select(User).where(User.mastodon_account_id.in_(accounts))).scalars().all()} if accounts else {}
    disc = {d.status_id: d.group_id for d in db.execute(select(FeedDiscussion).where(
        FeedDiscussion.status_id.in_([str(s.get("id")) for s in statuses]))).scalars().all()} if statuses else {}
    out = []
    for s in statuses:
        u = users.get(s.get("account_id"))
        if u is not None and (u.id in blocked or u.status in ("banned", "deleted")):
            continue
        if words and matches is not None and matches(words, str(s.get("text") or "")):
            continue
        item = dict(s)
        item["author"] = _display(db, u, viewer_id) if u else None
        gid = disc.get(str(s.get("id")))
        # Only members get the group link; others get "Discuss", which joins them first (review #12).
        item["discuss_group_id"] = gid if gid and is_member(db, gid, viewer_id) else None
        out.append(item)
    return out


def home(db: Session, viewer: User, limit: int = 40, max_id: str | None = None) -> list[dict[str, Any]]:
    acct = require_account(viewer)
    return enrich(db, get_social_bridge().home_timeline(acct, limit=limit, max_id=max_id), viewer.id)


def index_status(db: Session, status: dict[str, Any]) -> FeedPost | None:
    sid = str(status.get("status_id") or status.get("id") or "")
    acct = status.get("account_id")
    if not sid or not acct:
        return None
    text = (status.get("text") or "")[:5000]
    row = db.execute(select(FeedPost).where(FeedPost.status_id == sid)).scalar_one_or_none()
    if row is None:
        row = FeedPost(status_id=sid, account_id=str(acct))
        db.add(row)
    u = user_for_account(db, str(acct))
    row.user_id = u.id if u else None
    row.text = text
    row.visibility = status.get("visibility") or "public"
    row.posted_at = ranking.parse_time(status.get("created_at")) or utcnow()
    # Only public and quiet-public text is ever turned into a vector; followers-only and direct posts are not.
    row.embedding = embed_one(text) if text.strip() and row.visibility in ("public", "unlisted") else None
    db.flush()
    return row


def rank_for_you(db: Session, viewer: User, limit: int = 40, weights: ranking.Weights | None = None,
                 now=None) -> list[dict[str, Any]]:
    acct = require_account(viewer)
    social = get_social_bridge()
    home_tl = social.home_timeline(acct, limit=100)
    in_ids = {str(s["id"]) for s in home_tl}
    cands = [(s, True) for s in home_tl] + [(s, False) for s in social.public_timeline(limit=100) if str(s["id"]) not in in_ids]
    ids = [str(s["id"]) for s, _ in cands]
    stored = {p.status_id: p.embedding for p in db.execute(select(FeedPost).where(FeedPost.status_id.in_(ids))).scalars().all()} if ids else {}
    vec = None
    try:
        from agora.modules.matching.api import fingerprint_vector

        vec = fingerprint_vector(db, viewer.id)
    except Exception:  # noqa: BLE001
        vec = None
    candidates = []
    for s, inn in cands:
        emb = stored.get(str(s["id"]))
        if emb is None and vec and (s.get("text") or "").strip():
            emb = embed_one(s["text"])
        candidates.append(ranking.Candidate(status=s, in_network=inn, embedding=emb))
    blocked_users = _blocked(db, viewer.id)
    blocked_accts = set()
    if blocked_users:
        blocked_accts = {a for a in db.execute(select(User.mastodon_account_id).where(User.id.in_(blocked_users))).scalars().all() if a}
    top = ranking.rank(candidates, vec, now or utcnow(), acct, blocked_accts, weights, limit)
    enriched = {str(s["id"]): s for s in enrich(db, [c.status for c in top], viewer.id)}
    out = []
    for c in top:
        item = enriched.get(str(c.status["id"]))
        if item is not None:
            item["score"] = round(c.score, 4)
            item["in_network"] = c.in_network
            out.append(item)
    return out


def suggestions(db: Session, viewer: User, limit: int = 5) -> dict[str, Any]:
    people: list[dict[str, Any]] = []
    try:
        from agora.modules.matching.api import search_people
        from agora.modules.profile.api import profile_text

        text = profile_text(db, viewer.id) or ""
        exclude = _blocked(db, viewer.id) | {viewer.id}
        exclude |= _muted(db, viewer.id)
        try:
            hits = search_people(db, text, exclude_user_ids=tuple(exclude), limit=limit, viewer_id=viewer.id,
                                  basis="matching")  # own-profile query; why is visibility-filtered (N4)
        except TypeError:  # an older matching api without viewer_id
            hits = search_people(db, text, exclude_user_ids=tuple(exclude), limit=limit)
        for r in hits:
            u = db.get(User, r["user_id"])
            if u is None or u.status != "active" or not _teen_ok(db, viewer.id, u.id):
                continue
            people.append({**_display(db, u, viewer.id), "score": r.get("score"), "why": r.get("why")})
    except Exception:  # noqa: BLE001
        people = []
    blocked = _blocked(db, viewer.id)
    groups = []
    for g in db.execute(select(Group).where(Group.kind == "discuss", Group.status == "open")
                        .order_by(Group.created_at.desc()).limit(50)).scalars().all():
        if g.created_by in blocked or is_member(db, g.id, viewer.id):
            continue
        groups.append({"group_id": g.id, "name": g.name, "status_id": (g.meta or {}).get("status_id")})
        if len(groups) >= limit:
            break
    return {"people": people, "groups": groups}


def follow(db: Session, viewer: User, target_id: str, on: bool = True) -> None:
    acct = require_account(viewer)
    target = db.get(User, target_id)
    if target is None or not target.mastodon_account_id or target.id == viewer.id:
        raise NotFound("user not found")
    if _is_blocked(db, viewer.id, target.id):
        raise Forbidden("not allowed")
    if on and not _teen_ok(db, viewer.id, target.id):
        # Third-pass N8: the teen rule (share a group or be connected) applies to follows as to every other contact
        # path. Same neutral answer as a block. Unfollowing is always allowed.
        raise Forbidden("not allowed")
    bridge = get_social_bridge()
    if on:
        bridge.follow(acct, target.mastodon_account_id)
        events.publish(db, "feed.followed", {"follower_id": viewer.id, "followee_id": target.id})
    else:
        bridge.unfollow(acct, target.mastodon_account_id)


def discuss(db: Session, viewer: User, status_id: str) -> dict[str, Any]:
    status = get_social_bridge().get_status(status_id)
    if status is None or status.get("visibility", "public") != "public":
        raise NotFound("post not found")
    author = user_for_account(db, str(status.get("account_id")))
    if author is not None and _is_blocked(db, viewer.id, author.id):
        raise NotFound("post not found")
    d = db.execute(select(FeedDiscussion).where(FeedDiscussion.status_id == status_id)).scalar_one_or_none()
    created = False
    if d is None:
        snippet = " ".join((status.get("text") or "").split())[:60]
        group = create_group(db, f"Discuss: {snippet}" if snippet else "Discuss a post", viewer.id,
                             description="Group discussion of a feed post", kind="discuss",
                             meta={"status_id": status_id})
        d = FeedDiscussion(status_id=status_id, group_id=group.id, created_by=viewer.id)
        db.add(d)
        db.flush()
        post_to_group(db, group.id, f"Discussing this post: {status.get('url') or status_id}", topic="post")
        created = True
    elif not is_member(db, d.group_id, viewer.id):
        add_member(db, d.group_id, viewer.id)
    return {"group_id": d.group_id, "status_id": status_id, "created": created}


def create_post(db: Session, viewer: User, text: str, visibility: str = "public") -> dict[str, Any]:
    """A member's own post, written in Agora and posted to their linked feed with their own token (LIVE-053)."""
    text = (text or "").strip()
    if not text or len(text) > 500:
        raise BadRequest("a post must be 1-500 characters")
    if visibility not in ("public", "unlisted", "private"):
        raise BadRequest("bad visibility")
    _check_post_text(text)
    text = _safe_mentions(db, viewer, text)
    from agora.core.bridge import post_status_and_publish

    sid = post_status_and_publish(db, viewer.id, require_account(viewer), text, visibility)
    events.publish(db, "feed.posted", {"user_id": viewer.id, "status_id": sid})
    return {"status_id": sid}


def _safe_mentions(db: Session, viewer: User, text: str) -> str:
    """Review safety #1: no @mention reaches a younger member the author may not contact (mentions.py)."""
    from .mentions import guard_mentions

    return guard_mentions(db, viewer, text, lambda a, b: _teen_ok(db, a, b) and not _is_blocked(db, a, b))


def _check_post_text(text: str) -> None:
    try:
        from agora.modules.moderation.api import check_text
    except ImportError:
        return
    ok, reasons = check_text(text)
    if not ok:
        raise BadRequest("text not allowed: " + ", ".join(reasons))


def share_summary(db: Session, viewer: User, group_id: str, text: str, visibility: str = "public") -> dict[str, Any]:
    if not is_member(db, group_id, viewer.id):
        raise Forbidden("not a member of this group")
    text = (text or "").strip()
    if not text or len(text) > 2000:
        raise BadRequest("summary must be 1-2000 characters")
    if visibility not in ("public", "unlisted"):
        raise BadRequest("bad visibility")
    try:
        from agora.modules.moderation.api import check_text

        ok, reasons = check_text(text)
        if not ok:
            raise BadRequest("text not allowed: " + ", ".join(reasons))
    except ImportError:
        pass
    text = _safe_mentions(db, viewer, text)
    from agora.core.bridge import post_status_and_publish

    sid = post_status_and_publish(db, viewer.id, require_account(viewer), text, visibility)
    events.publish(db, "feed.summary_shared", {"group_id": group_id, "user_id": viewer.id, "status_id": sid})
    return {"status_id": sid}
