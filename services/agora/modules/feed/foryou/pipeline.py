"""The For you pipeline: viewer context -> candidate sources -> safety filters -> scoring -> re-read with the
member's own token -> varied selection. Shape after X's Home Mixer (docs/feed/for-you-design.md); every rule that
decides whether a post may be shown at all lives in `_admit` and `_hydrate`, separate from ranking.

Fail closed: when a safety lookup cannot be made the request fails (503, from feed.service) or the post is dropped.
Nothing about what was shown, dropped or why is stored or logged per member.
"""
from __future__ import annotations

import hashlib
import importlib
import logging
from collections import Counter, OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.bridge import get_social_bridge
from agora.core.embeddings import embed_one
from agora.core.ids import utcnow
from agora.core.models import Group, GroupMember, User

from .. import service
from ..models import FeedPost
from ..ranking import parse_time
from . import explain, prefs
from .params import DEFAULT, Params
from .scoring import CONTENT_AUDIENCES, Candidate, Taste, pick, score

log = logging.getLogger(__name__)

# Groups that do not make two people "group-mates" (self-join or single-purpose rooms), as in moderation/teen.py.
NON_TIE_GROUP_KINDS = frozenset({"discuss", "interview", "ai_room", "paper_room"})
MAX_GROUP_MATES = 2000
MAX_SEEN = 300


@dataclass
class Viewer:
    user: User
    acct: str
    prefs: dict[str, Any]
    blocked: set[str]  # user ids, either direction
    muted: set[str]
    connections: set[str]
    group_mates: set[str]
    minor: bool
    fields: dict[str, str]  # lower-case -> as the viewer wrote it
    taste: Taste
    hidden: set[str]  # status ids the viewer marked "show less"
    seen: set[str]
    personalized: bool


@dataclass
class Result:
    items: list[dict[str, Any]]
    personalized: bool
    cold_start: bool  # personalisation is on but there is no research profile to use yet
    dropped: Counter = field(default_factory=Counter)  # internal (tests, debugging): never returned to a member


# ---- small process-local cache of on-the-fly embeddings of public posts (keyed by a hash of the text, not the text)
_EMBED_CACHE: OrderedDict[str, list[float]] = OrderedDict()
_EMBED_CACHE_MAX = 4000


def _embed_cached(text: str) -> list[float]:
    key = hashlib.blake2b(text.encode(), digest_size=16).hexdigest()
    hit = _EMBED_CACHE.get(key)
    if hit is not None:
        _EMBED_CACHE.move_to_end(key)
        return hit
    vec = embed_one(text)
    _EMBED_CACHE[key] = vec
    while len(_EMBED_CACHE) > _EMBED_CACHE_MAX:
        _EMBED_CACHE.popitem(last=False)
    return vec


# ---- viewer context
def _optional(fn_path: str, default: Any, *args: Any) -> Any:
    """A lookup that only adds ranking signal (never a safety rule): missing module or failure = `default`."""
    module, _, name = fn_path.rpartition(".")
    try:
        return getattr(importlib.import_module(module), name)(*args)
    except Exception:  # signal only
        log.debug("for_you optional lookup failed: %s", fn_path, exc_info=True)
        return default


def _group_mates(db: Session, user_id: str) -> set[str]:
    mine = db.execute(
        select(Group.id).join(GroupMember, GroupMember.group_id == Group.id)
        .where(GroupMember.user_id == user_id, GroupMember.left_at.is_(None), Group.status != "archived",
               Group.kind.notin_(NON_TIE_GROUP_KINDS))).scalars().all()
    if not mine:
        return set()
    ids = db.execute(select(GroupMember.user_id).where(
        GroupMember.group_id.in_(mine), GroupMember.left_at.is_(None), GroupMember.user_id != user_id)
        .limit(MAX_GROUP_MATES)).scalars().all()
    return set(ids)


def build_viewer(db: Session, user: User, seen: list[str] | None, p: Params) -> Viewer:
    pv = prefs.values(db, user.id)
    personalize = bool(pv["personalize"])
    profile = _optional("agora.modules.profile.api.get_profile", None, db, user.id) or {}
    taste = prefs.taste(db, user.id, bool(pv["learn_from_activity"]), p)
    if personalize:
        taste.interest = _optional("agora.modules.matching.api.fingerprint_vector", None, db, user.id)
        asked = [str(q).strip() for q in (profile.get("open_questions") or []) if str(q).strip()]
        taste.questions = [_embed_cached(q[:1000]) for q in asked[: p.max_open_questions]]  # the member's own text
    else:
        taste.more = []  # personalisation off: nothing about the member's interests shapes the order
    return Viewer(
        user=user, acct=service.require_account(user), prefs=pv,
        blocked=service._blocked(db, user.id),  # raises 503 when it cannot be established
        muted=service._muted(db, user.id),
        connections=set(_optional("agora.modules.requests.api.connections_of", [], db, user.id) or []),
        group_mates=_group_mates(db, user.id),
        minor=prefs.is_minor(db, user.id),
        fields={str(f).strip().lower(): str(f).strip() for f in (profile.get("fields") or []) if str(f).strip()},
        taste=taste, hidden=prefs.hidden_status_ids(db, user.id),
        seen={str(s)[:64] for s in (seen or [])[:MAX_SEEN]}, personalized=personalize,
    )


# ---- candidate sources
def _paged(fetch: Any, pages: int, page_size: int) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    known: set[str] = set()
    max_id: str | None = None
    for _ in range(max(pages, 1)):
        batch = fetch(limit=page_size, max_id=max_id) or []
        new = [s for s in batch if str(s.get("timeline_id") or s.get("id")) not in known]
        if not new:
            break
        out.extend(new)
        known.update(str(s.get("timeline_id") or s.get("id")) for s in new)
        max_id = str(batch[-1].get("timeline_id") or batch[-1].get("id"))
        if len(batch) < page_size:
            break
    return out


def _index_stub(row: FeedPost) -> dict[str, Any]:
    """A candidate known only from Agora's index. It is shown only after the engine returns it to the viewer."""
    return {"id": row.status_id, "account_id": row.account_id, "text": row.text, "visibility": row.visibility,
            "created_at": row.posted_at.isoformat() if row.posted_at else None, "favourited": None}


def gather(db: Session, v: Viewer, now: datetime, p: Params) -> dict[str, Candidate]:
    bridge = get_social_bridge()
    cands: dict[str, Candidate] = {}

    def add(status: dict[str, Any], source: str, viewer_read: bool) -> Candidate | None:
        sid = str(status.get("id") or "")
        if not sid:
            return None
        c = cands.get(sid)
        if c is None:
            c = cands[sid] = Candidate(status=dict(status), viewer_read=viewer_read)
        elif viewer_read and not c.viewer_read:  # prefer the copy read with the viewer's token
            c.status, c.viewer_read = dict(status), True
        c.sources.add(source)
        return c

    try:
        following = {str(a) for a in bridge.following(v.acct)}
    except Exception:  # noqa: BLE001 - the home timeline below still tells us whom they follow
        following = set()
    # 1. following: the member's own timeline, read with their token (the engine decides what they may see).
    for s in _paged(lambda limit, max_id: bridge.home_timeline(v.acct, limit=limit, max_id=max_id),
                    p.following_pages, p.page_size):
        c = add(s, "following", True)
        if c is None:
            continue
        if s.get("boosted_by_account_id"):
            c.via_repost = True
        elif str(s.get("account_id")) != v.acct:
            following.add(str(s.get("account_id")))  # a plain post in their timeline: they follow the author
    # 2. recent: the public timeline.
    for s in _paged(lambda limit, max_id: bridge.public_timeline(limit=limit, max_id=max_id), p.recent_pages, p.page_size):
        add(s, "recent", False)
    cutoff = now - timedelta(days=p.max_age_days_out_of_network)
    public = (FeedPost.visibility == "public", FeedPost.posted_at >= cutoff, FeedPost.account_id != v.acct)
    # 3. similar: nearest public posts to the member's own research profile.
    if v.taste.interest is not None:
        from agora.core.db import nearest

        for row, _sim in nearest(db, FeedPost, FeedPost.embedding, v.taste.interest, k=p.similar_k, where=public):
            add(_index_stub(row), "similar", False)
    # 4. circle: public posts by connections and group-mates.
    circle = (v.connections | v.group_mates) - v.blocked - v.muted
    if circle:
        rows = db.execute(select(FeedPost).where(FeedPost.user_id.in_(circle), *public)
                          .order_by(FeedPost.posted_at.desc()).limit(p.circle_k)).scalars().all()
        for row in rows:
            add(_index_stub(row), "circle", False)
    for c in cands.values():
        c.mine = c.account_id == v.acct
        c.follows_author = c.account_id in following and not c.mine
        c.seen = c.sid in v.seen
    return cands


# ---- admission: may this post be shown to this viewer at all?
def _admit(db: Session, v: Viewer, cands: dict[str, Candidate], now: datetime, p: Params, dropped: Counter) -> list[Candidate]:
    accounts = {c.account_id for c in cands.values()}
    users = {u.mastodon_account_id: u for u in db.execute(
        select(User).where(User.mastodon_account_id.in_(accounts))).scalars().all()} if accounts else {}
    opted_out = prefs.not_recommendable(db, {u.id for u in users.values()})
    words, matches = service._muted_words(db, v.user.id)
    minor_cache: dict[str, bool] = {}
    pair_cache: dict[str, bool] = {}

    def author_minor(uid: str) -> bool:
        if uid not in minor_cache:
            minor_cache[uid] = prefs.is_minor(db, uid)  # unknown counts as a younger member
        return minor_cache[uid]

    def pair_ok(uid: str) -> bool:
        if uid not in pair_cache:
            pair_cache[uid] = service._teen_ok(db, v.user.id, uid)  # uncertain = no
        return pair_cache[uid]

    def reason(c: Candidate) -> str | None:
        s = c.status
        if not c.account_id or parse_time(s.get("created_at")) is None:
            return "incomplete"
        if c.mine:
            return "own_post"
        if c.sid in v.hidden:
            return "asked_for_less"
        if c.visibility == "direct":
            return "direct"
        oon = not c.in_network and not c.via_repost  # nothing but Agora's suggestion brings this post to the viewer
        if not c.in_network and c.visibility != "public":
            return "not_public"
        age = now - parse_time(s.get("created_at"))  # type: ignore[operator]
        if age > timedelta(days=p.max_age_days_out_of_network if oon else p.max_age_days_in_network):
            return "too_old"
        if oon and c.reply_to:
            return "reply_out_of_network"
        if not str(s.get("text") or "").strip() and not s.get("media") and not c.in_network:
            return "empty"
        u = users.get(c.account_id)
        if u is None:
            return "unknown_author" if not c.in_network else None
        c.author_user_id = u.id
        if u.status in ("banned", "deleted") or (not c.in_network and u.status != "active"):
            return "author_unavailable"
        if u.id in v.blocked:
            return "blocked"
        if u.id in v.muted:
            return "muted"
        if words and matches is not None and matches(words, str(s.get("text") or "")):
            return "muted_word"
        a_minor = author_minor(u.id)
        if a_minor != v.minor and not pair_ok(u.id):
            return "younger_member_rule"
        if not c.in_network:
            if a_minor:
                return "younger_author_not_suggested"
            if u.id in opted_out:
                return "author_opted_out"
            if v.minor and (s.get("sensitive") or s.get("spoiler_text")):
                return "sensitive_for_younger_viewer"
        c.connected = u.id in v.connections
        c.group_mate = u.id in v.group_mates
        return None

    kept = []
    for c in cands.values():
        why = reason(c)
        if why is None:
            kept.append(c)
        else:
            dropped[why] += 1
    return kept


# ---- features that need lookups
def _shared_fields(db: Session, v: Viewer, kept: list[Candidate]) -> None:
    """Fields the author lists that the viewer also lists: only author fields this viewer may see (profile
    visibility), so the signal and its explanation cannot reveal a hidden field."""
    if not v.personalized or not v.fields:
        return
    try:
        from agora.modules.profile.api import visible_profile
    except ImportError:
        return
    cache: dict[str, list[str]] = {}
    for c in kept:
        uid = c.author_user_id
        if not uid:
            continue
        if uid not in cache:
            try:
                prof = visible_profile(db, uid, v.user.id) or {}
            except Exception:
                log.warning("safety_check_failed check=visible_profile", exc_info=True)
                prof = {}
            cache[uid] = [v.fields[k] for k in dict.fromkeys(str(f).strip().lower() for f in prof.get("fields") or [])
                          if k in v.fields]
        c.shared_fields = cache[uid]


def _research_match(db: Session, v: Viewer, kept: list[Candidate], p: Params) -> None:
    """How well the viewer and each author match as researchers: the matching module's own measure, which is built
    only from fields a member has not marked private. Authors hidden from matching get no score. Signal only."""
    if not v.personalized or v.taste.interest is None:
        return
    try:
        from agora.modules.matching.api import similarity
        from agora.modules.profile.api import hidden_from_matching
    except ImportError:
        return
    cache: dict[str, float] = {}
    for c in kept:
        uid = c.author_user_id
        if not uid:
            continue
        if uid not in cache:
            if len(cache) >= p.match_authors:
                continue
            try:
                cache[uid] = 0.0 if hidden_from_matching(db, uid) else max(float(similarity(db, v.user.id, uid)), 0.0)
            except Exception:
                log.debug("for_you research match lookup failed", exc_info=True)
                cache[uid] = 0.0
        c.match = min(cache[uid], 1.0)


def _embeddings(db: Session, v: Viewer, kept: list[Candidate], p: Params) -> None:
    """Vectors for public and quiet-public posts only: from the index, else computed now (bounded). Followers-only
    text is never embedded."""
    if v.taste.interest is None and not v.taste.more and not v.taste.less and not v.taste.questions:
        return  # nothing to compare with
    want = [c for c in kept if c.visibility in CONTENT_AUDIENCES and str(c.status.get("text") or "").strip()]
    if not want:
        return
    stored = {r.status_id: r.embedding for r in db.execute(select(FeedPost).where(
        FeedPost.status_id.in_([c.sid for c in want]), FeedPost.visibility.in_(CONTENT_AUDIENCES))).scalars().all()}
    budget = p.embed_budget
    for c in want:
        emb = stored.get(c.sid)
        if emb is None and budget > 0:
            emb = _embed_cached(str(c.status["text"])[:5000])
            budget -= 1
        c.embedding = emb


# ---- re-read with the member's own token
def _hydrate(v: Viewer, pool: list[Candidate], dropped: Counter) -> list[Candidate]:
    """Every post not read with the viewer's token is read again with it: the engine, not Agora's index, has the last
    word on whether this member may see it (deleted, audience, engine-side blocks). If that read is impossible,
    only posts the engine itself listed as public stay."""
    need = [c for c in pool if not c.viewer_read]
    if not need:
        return pool
    bridge = get_social_bridge()
    fresh: dict[str, dict[str, Any]] | None = None
    read = getattr(bridge, "statuses_as", None)
    if callable(read):
        try:
            fresh = {}
            ids = [c.sid for c in need]
            for i in range(0, len(ids), 40):
                fresh.update({str(s["id"]): s for s in read(v.acct, ids[i:i + 40]) or []})
        except Exception:
            log.warning("for_you hydration failed", exc_info=True)
            fresh = None
    out = []
    for c in pool:
        if c.viewer_read:
            out.append(c)
        elif fresh is None:
            if "recent" in c.sources and c.visibility == "public":
                out.append(c)
            else:
                dropped["unverified"] += 1
        elif c.sid not in fresh:
            dropped["not_visible"] += 1
        else:
            new = fresh[c.sid]
            if str(new.get("account_id")) != c.account_id or (not c.in_network and new.get("visibility", "public") != "public"):
                dropped["not_visible"] += 1
                continue
            c.status = {**c.status, **new}
            c.viewer_read = True
            if c.reply_to and not c.in_network and not c.via_repost:  # the fresh copy says it is a reply
                dropped["reply_out_of_network"] += 1
                continue
            out.append(c)
    return out


def run(db: Session, user: User, limit: int = 40, seen: list[str] | None = None, p: Params = DEFAULT,
        now: datetime | None = None) -> Result:
    now = now or utcnow()
    limit = min(max(limit, 1), 100)
    v = build_viewer(db, user, seen, p)
    dropped: Counter = Counter()
    kept = _admit(db, v, gather(db, v, now, p), now, p, dropped)
    _shared_fields(db, v, kept)
    _research_match(db, v, kept, p)
    _embeddings(db, v, kept, p)
    score(kept, v.taste, now, p)
    kept.sort(key=lambda c: (c.score, c.sid), reverse=True)
    pool = _hydrate(v, kept[: min(max(limit * p.hydrate_factor, 60), 200)], dropped)
    emb = score(pool, v.taste, now, p)  # counters may have changed with the fresh copy
    chosen = pick(pool, emb, limit, p)
    enriched = {str(s["id"]): s for s in service.enrich(db, [c.status for c in chosen], user.id)}  # defence in depth
    items = []
    for c in chosen:
        item = enriched.get(c.sid)
        if item is None:
            dropped["final_check"] += 1
            continue
        item["score"] = round(c.score, 4)
        item["in_network"] = c.in_network
        item["why"] = explain.why(c)
        items.append(item)
    return Result(items=items, personalized=v.personalized,
                  cold_start=v.personalized and v.taste.interest is None, dropped=dropped)
