"""Home interactions against a real feed engine (Mastodon, unmodified): replies with audience, likes, reposts,
bookmarks, threads, photo upload with metadata stripped, content warnings, delete. Skipped unless the live-local
harness has set AGORA_LIVE_MASTODON_* (scripts/live_local.sh)."""
from __future__ import annotations

import io
import os
import time

import pytest
from PIL import Image

from agora.modules.bridge.mastodon_client import MastodonBridge
from agora.modules.bridge.token_store import InMemoryTokenStore
from agora.modules.feed import media

URL = os.environ.get("AGORA_LIVE_MASTODON_URL", "")
ADMIN = os.environ.get("AGORA_LIVE_MASTODON_ADMIN_TOKEN", "")
APP = os.environ.get("AGORA_LIVE_MASTODON_APP_TOKEN", "")
PEOPLE = [p.split(":", 1) for p in os.environ.get("AGORA_LIVE_MASTODON_PEOPLE", "").split(",") if ":" in p]
pytestmark = pytest.mark.skipif(not (URL and ADMIN and APP and len(PEOPLE) >= 2), reason="needs a live feed engine")


@pytest.fixture
def bridge() -> MastodonBridge:
    store = InMemoryTokenStore()
    for account_id, token in PEOPLE:
        store.set(account_id, token)
    return MastodonBridge(URL, ADMIN, store, app_token=APP)


@pytest.fixture
def ann_bob() -> tuple[str, str]:
    return PEOPLE[0][0], PEOPLE[1][0]


def _eventually(fn, tries: int = 30, wait: float = 0.5):
    for _ in range(tries):
        out = fn()
        if out:
            return out
        time.sleep(wait)
    return fn()


def test_like_repost_bookmark_state_is_per_member(bridge, ann_bob):
    ann, bob = ann_bob
    sid = bridge.post_rich(ann, "live: a public finding", "public")
    s = bridge.favourite(bob, sid, True)
    assert s["favourited"] is True and s["favourites"] == 1
    s = bridge.reblog(bob, sid, True, "public")
    assert s["id"] == sid and s["reblogged"] is True and s["reblogs"] == 1
    assert bridge.bookmark(bob, sid, True)["bookmarked"] is True
    assert sid in [x["id"] for x in bridge.bookmarks(bob)]
    assert sid not in [x["id"] for x in bridge.bookmarks(ann)]  # bookmarks are private
    mine = bridge.status_as(ann, sid)
    assert (mine["favourited"], mine["bookmarked"], mine["favourites"]) == (False, False, 1)
    many = bridge.statuses_as(bob, [sid])
    assert many and (many[0]["favourited"], many[0]["reblogged"], many[0]["bookmarked"]) == (True, True, True)
    # The admin-read public timeline must not claim a viewer state
    pub = _eventually(lambda: [x for x in bridge.public_timeline() if x["id"] == sid])
    assert pub and pub[0]["favourited"] is None
    for fn in (bridge.favourite, bridge.bookmark):
        fn(bob, sid, False)
    out = bridge.reblog(bob, sid, False)
    assert out["reblogged"] is False
    final = bridge.status_as(bob, sid)
    assert (final["favourited"], final["reblogged"], final["bookmarked"]) == (False, False, False)
    bridge.delete_status(sid, ann)


def test_repost_unwraps_in_home_timeline(bridge, ann_bob):
    """Carol follows Bob; Bob reposts Ann's post; Carol's home shows Ann's post, marked as Bob's repost. (The engine
    never shows Ann reposts of her own posts, so the reader is a third person.)"""
    if len(PEOPLE) < 3:
        pytest.skip("needs 3 accounts")
    ann, bob = ann_bob
    carol = PEOPLE[2][0]
    bridge.follow(carol, bob)
    sid = bridge.post_rich(ann, "live: repost me", "public")
    bridge.reblog(bob, sid, True)
    home = _eventually(lambda: [x for x in bridge.home_timeline(carol) if x.get("timeline_id") and x["id"] == sid])
    assert home, "the repost never reached the follower's home timeline"
    item = home[0]
    assert item["boosted_by_account_id"] == bob and item["account_id"] == ann and item["text"] == "live: repost me"
    assert item["timeline_id"] != sid and item["reblogged"] is False  # Carol's own state, not Bob's
    bridge.reblog(bob, sid, False)
    bridge.delete_status(sid, ann)


def test_followers_only_reply_thread_and_content_warning(bridge, ann_bob):
    ann, bob = ann_bob
    bridge.unfollow(bob, ann)  # start as a stranger (re-runs reuse the accounts)
    root = bridge.post_rich(ann, "live: followers only question", "private", spoiler_text="unpublished")
    s = bridge.status_as(ann, root)
    assert s["visibility"] == "private" and s["spoiler_text"] == "unpublished" and s["sensitive"] is True
    assert bridge.status_as(bob, root) is None  # not a follower yet: the engine hides it
    bridge.follow(bob, ann)
    assert _eventually(lambda: bridge.status_as(bob, root))
    with pytest.raises(Exception) as exc:  # a follower still may not repost a followers-only post
        bridge.reblog(bob, root, True)
    assert getattr(exc.value, "status", None) in (403, 404, 422)
    reply = bridge.post_rich(bob, "@" + _acct(bridge, ann) + " live: my answer", "private", in_reply_to=root)
    ctx = _eventually(lambda: bridge.context(ann, root)["descendants"])
    assert [d["id"] for d in ctx] == [reply] and ctx[0]["in_reply_to_id"] == root
    assert [a["id"] for a in bridge.context(bob, reply)["ancestors"]] == [root]
    bridge.delete_status(reply, bob)
    bridge.delete_status(root, ann)


def _acct(bridge: MastodonBridge, account_id: str) -> str:
    return bridge._call("GET", f"/api/v1/accounts/{account_id}", bridge.admin_token)["acct"]


def test_photo_upload_is_clean_and_keeps_alt(bridge, ann_bob):
    ann, _ = ann_bob
    img = Image.new("RGB", (80, 60), (40, 120, 200))
    exif = Image.Exif()
    exif[0x010F] = "SecretCam"
    raw = io.BytesIO()
    img.save(raw, "JPEG", exif=exif.tobytes(), comment=b"lab-name")
    m = media.upload(bridge, ann, raw.getvalue(), "A blue test card")
    assert m["id"] and m["description"] == "A blue test card"
    sid = bridge.post_rich(ann, "", "public", media_ids=[m["id"]])
    s = _eventually(lambda: (x := bridge.status_as(ann, sid)) and x["media"] and x["media"][0]["url"] and x)
    assert s["media"][0]["description"] == "A blue test card" and s["media"][0]["type"] == "image"
    import httpx

    served = httpx.get(s["media"][0]["url"].replace(_public_base(s["media"][0]["url"]), URL), timeout=15).content
    assert b"SecretCam" not in served and b"lab-name" not in served
    bridge.delete_status(sid, ann)


def _public_base(url: str) -> str:
    from urllib.parse import urlsplit

    u = urlsplit(url)
    return f"{u.scheme}://{u.netloc}"
