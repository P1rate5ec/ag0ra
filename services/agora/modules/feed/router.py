from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, File, Form, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human, require_member_human
from agora.core.db import get_db
from agora.core.errors import NotFound
from agora.core.models import User

from . import deadends, interactions, service
from . import media as media_mod

router = APIRouter(prefix="/feed", tags=["feed"])


def _me(db: Session, p: Principal) -> User:
    u = db.get(User, p.user_id)
    if u is None:
        raise NotFound("user not found")
    return u


@router.get("/home")
def home(limit: int = 40, max_id: str | None = None, db: Session = Depends(get_db), p: Principal = Depends(get_principal)):
    """`feed_linked: false` (and no items) until the member connects their feed; the web shows "Connect your feed"."""
    me = _me(db, p)
    if not me.mastodon_account_id:
        return {"items": [], "feed_linked": False}
    items = service.home(db, me, min(max(limit, 1), 100), max_id)
    return {"items": interactions.decorate(db, me, items), "feed_linked": True}


@router.get("/for-you")
def for_you(limit: int = 40, db: Session = Depends(get_db), p: Principal = Depends(get_principal)):
    me = _me(db, p)
    if not me.mastodon_account_id:
        return {"items": [], "feed_linked": False}
    return {"items": interactions.decorate(db, me, service.rank_for_you(db, me, min(max(limit, 1), 100))), "feed_linked": True}


@router.get("/suggestions")
def suggestions(limit: int = 5, db: Session = Depends(get_db), p: Principal = Depends(get_principal)):
    return service.suggestions(db, _me(db, p), min(max(limit, 1), 20))


@router.post("/follow/{user_id}")
def follow(user_id: str, db: Session = Depends(get_db), p: Principal = Depends(require_member_human)):
    service.follow(db, _me(db, p), user_id, True)
    return {"following": True}


@router.delete("/follow/{user_id}")
def unfollow(user_id: str, db: Session = Depends(get_db), p: Principal = Depends(require_human)):
    service.follow(db, _me(db, p), user_id, False)
    return {"following": False}


@router.post("/posts/{status_id}/discuss")
def discuss(status_id: str, db: Session = Depends(get_db), p: Principal = Depends(require_member_human)):
    return service.discuss(db, _me(db, p), status_id)


Audience = Literal["public", "unlisted", "private", "direct"]


class PostIn(BaseModel):
    """`visibility` is the audience: public, unlisted (public but kept out of public timelines), private (followers
    only) or direct (only people mentioned). `spoiler_text` is a content warning shown before the post."""
    text: str = Field(default="", max_length=500)
    visibility: Audience = "public"
    media_ids: list[str] = Field(default_factory=list, max_length=4)
    spoiler_text: str = Field(default="", max_length=200)
    sensitive: bool = False


@router.post("/posts", status_code=201)
def create_post(body: PostIn, db: Session = Depends(get_db), p: Principal = Depends(require_member_human)):
    return interactions.compose(db, _me(db, p), body.text, body.visibility, body.media_ids, body.spoiler_text, body.sensitive)


class ReplyIn(PostIn):
    visibility: Audience | None = None  # type: ignore[assignment]  # default: the parent's audience


@router.post("/posts/{status_id}/replies", status_code=201)
def reply(status_id: str, body: ReplyIn, db: Session = Depends(get_db), p: Principal = Depends(require_member_human)):
    me = _me(db, p)
    return interactions.compose(db, me, body.text, body.visibility or "public", body.media_ids, body.spoiler_text,
                                body.sensitive, in_reply_to=status_id)


@router.get("/posts/{status_id}")
def get_thread(status_id: str, db: Session = Depends(get_db), p: Principal = Depends(get_principal)):
    """The post with the replies above (ancestors) and below (descendants) it that this member may see."""
    return interactions.thread(db, _me(db, p), status_id)


@router.delete("/posts/{status_id}")
def delete_post(status_id: str, db: Session = Depends(get_db), p: Principal = Depends(require_human)):
    interactions.delete_post(db, _me(db, p), status_id)
    return {"deleted": True}


@router.post("/posts/{status_id}/like")
def like(status_id: str, db: Session = Depends(get_db), p: Principal = Depends(require_member_human)):
    return interactions.like(db, _me(db, p), status_id, True)


@router.delete("/posts/{status_id}/like")
def unlike(status_id: str, db: Session = Depends(get_db), p: Principal = Depends(require_human)):
    return interactions.like(db, _me(db, p), status_id, False)


class RepostIn(BaseModel):
    visibility: Literal["public", "unlisted", "private"] = "public"


@router.post("/posts/{status_id}/repost")
def repost(status_id: str, body: RepostIn | None = None, db: Session = Depends(get_db),
           p: Principal = Depends(require_member_human)):
    return interactions.repost(db, _me(db, p), status_id, True, (body or RepostIn()).visibility)


@router.delete("/posts/{status_id}/repost")
def unrepost(status_id: str, db: Session = Depends(get_db), p: Principal = Depends(require_human)):
    return interactions.repost(db, _me(db, p), status_id, False)


@router.post("/posts/{status_id}/bookmark")
def bookmark(status_id: str, db: Session = Depends(get_db), p: Principal = Depends(require_human)):
    return interactions.bookmark(db, _me(db, p), status_id, True)


@router.delete("/posts/{status_id}/bookmark")
def unbookmark(status_id: str, db: Session = Depends(get_db), p: Principal = Depends(require_human)):
    return interactions.bookmark(db, _me(db, p), status_id, False)


@router.get("/bookmarks")
def bookmarks(limit: int = 40, max_id: str | None = None, db: Session = Depends(get_db), p: Principal = Depends(get_principal)):
    """Only the member sees their bookmarks; authors are not told."""
    me = _me(db, p)
    if not me.mastodon_account_id:
        return {"items": [], "feed_linked": False}
    return {"items": interactions.bookmarks(db, me, min(max(limit, 1), 40), max_id), "feed_linked": True}


@router.post("/media", status_code=201)
async def upload_media(file: UploadFile = File(...), alt: str = Form(""), db: Session = Depends(get_db),
                       p: Principal = Depends(require_member_human)):
    """Attach a photo: JPEG/PNG/WebP/GIF up to 8 MB, ALT text required. All metadata (location, camera, names) is
    removed before the photo leaves Agora. Returns {id, url, preview_url, description, processing}."""
    data = await file.read(media_mod.MAX_BYTES + 1)
    return interactions.upload_photo(db, _me(db, p), data, alt)


class SummaryIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    visibility: Literal["public", "unlisted"] = "public"


@router.post("/groups/{group_id}/share-summary")
def share_summary(group_id: str, body: SummaryIn, db: Session = Depends(get_db), p: Principal = Depends(require_member_human)):
    return service.share_summary(db, _me(db, p), group_id, body.text, body.visibility)


class DeadEndIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    body: str = Field(default="", max_length=10000)
    methods: list[str] = []
    visibility: Literal["private", "public"] = "private"


class DeadEndPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    body: str | None = Field(default=None, max_length=10000)
    methods: list[str] | None = None
    visibility: Literal["private", "public"] | None = None


@router.post("/dead-ends")
def create_dead_end(body: DeadEndIn, db: Session = Depends(get_db), p: Principal = Depends(require_human)):
    return deadends.view(deadends.create(db, p.user_id, body.title, body.body, body.methods, body.visibility))


@router.get("/dead-ends")
def search_dead_ends(q: str = "", method: str | None = None, limit: int = 20, db: Session = Depends(get_db),
                     p: Principal = Depends(get_principal)):
    return {"items": deadends.search(db, p.user_id, q, method, min(max(limit, 1), 50))}


@router.get("/dead-ends/{dead_end_id}")
def get_dead_end(dead_end_id: str, db: Session = Depends(get_db), p: Principal = Depends(get_principal)):
    return deadends.view(deadends.get(db, p.user_id, dead_end_id))


@router.patch("/dead-ends/{dead_end_id}")
def patch_dead_end(dead_end_id: str, body: DeadEndPatch, db: Session = Depends(get_db), p: Principal = Depends(require_human)):
    return deadends.view(deadends.update(db, p.user_id, dead_end_id, **body.model_dump(exclude_unset=True)))


@router.delete("/dead-ends/{dead_end_id}")
def delete_dead_end(dead_end_id: str, db: Session = Depends(get_db), p: Principal = Depends(require_human)):
    deadends.delete(db, p.user_id, dead_end_id)
    return {"deleted": True}
