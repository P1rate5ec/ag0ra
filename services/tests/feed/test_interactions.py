"""Home interactions: reply, like, repost, bookmark, delete, thread, photos, audience controls."""
import io
import sys
import types

import pytest
from fastapi import HTTPException
from PIL import Image

from agora.modules.feed import media
from tests.conftest import auth


def fake_module(monkeypatch, name, **fns):
    mod = types.ModuleType(name)
    for k, v in fns.items():
        setattr(mod, k, v)
    monkeypatch.setitem(sys.modules, name, mod)


def _post(client, user, **body):
    r = client.post("/v1/feed/posts", json={"text": "hello", **body}, headers=auth(user))
    assert r.status_code == 201, r.text
    return r.json()["status_id"]


def test_like_repost_bookmark_roundtrip_and_survive_reload(client, social, make_user):
    me, ann = make_user("Me"), make_user("Ann")
    sid = _post(client, ann, text="a public finding")
    social.follow(me.mastodon_account_id, ann.mastodon_account_id)
    r = client.post(f"/v1/feed/posts/{sid}/like", headers=auth(me)).json()
    assert r["favourited"] is True and r["favourites"] == 1
    r = client.post(f"/v1/feed/posts/{sid}/repost", json={"visibility": "unlisted"}, headers=auth(me)).json()
    assert r["reblogged"] is True and r["reblogs"] == 1
    assert client.post(f"/v1/feed/posts/{sid}/bookmark", headers=auth(me)).json()["bookmarked"] is True
    # Reload: the state comes back from the engine with the member's own view
    item = next(i for i in client.get("/v1/feed/home", headers=auth(me)).json()["items"] if i["id"] == sid)
    assert (item["favourited"], item["reblogged"], item["bookmarked"]) == (True, True, True)
    assert item["mine"] is False
    # ...and Ann's view of the same post is hers, not Me's
    item = next(i for i in client.get("/v1/feed/home", headers=auth(ann)).json()["items"] if i["id"] == sid)
    assert (item["favourited"], item["bookmarked"], item["mine"]) == (False, False, True)
    assert [b["id"] for b in client.get("/v1/feed/bookmarks", headers=auth(me)).json()["items"]] == [sid]
    assert client.get("/v1/feed/bookmarks", headers=auth(ann)).json()["items"] == []  # bookmarks are private
    for verb in ("like", "repost", "bookmark"):
        assert client.delete(f"/v1/feed/posts/{sid}/{verb}", headers=auth(me)).status_code == 200
    item = next(i for i in client.get("/v1/feed/home", headers=auth(me)).json()["items"] if i["id"] == sid)
    assert (item["favourited"], item["reblogged"], item["bookmarked"], item["favourites"]) == (False, False, False, 0)


def test_for_you_gets_the_viewers_own_state(client, social, make_user):
    me, ann = make_user(), make_user()
    sid = _post(client, ann, text="stranger post for you")
    client.post(f"/v1/feed/posts/{sid}/like", headers=auth(me))
    item = next(i for i in client.get("/v1/feed/for-you", headers=auth(me)).json()["items"] if i["id"] == sid)
    assert item["favourited"] is True


def test_reply_thread_and_audience_never_widens(client, social, make_user):
    me, ann = make_user("Me"), make_user("Ann")
    social.follow(me.mastodon_account_id, ann.mastodon_account_id)
    root = _post(client, ann, text="followers only question", visibility="private")
    r = client.post(f"/v1/feed/posts/{root}/replies", json={"text": "my answer", "visibility": "public"}, headers=auth(me))
    assert r.status_code == 201 and r.json()["visibility"] == "private"  # clamped to the parent's audience
    reply = r.json()["status_id"]
    t = client.get(f"/v1/feed/posts/{reply}", headers=auth(me)).json()
    assert t["status"]["in_reply_to_id"] == root and [a["id"] for a in t["ancestors"]] == [root]
    t = client.get(f"/v1/feed/posts/{root}", headers=auth(ann)).json()
    assert [d["id"] for d in t["descendants"]] == [reply] and t["status"]["replies"] == 1
    # A stranger who does not follow Ann cannot see, reply to or like the followers-only post
    stranger = make_user()
    assert client.get(f"/v1/feed/posts/{root}", headers=auth(stranger)).status_code == 404
    assert client.post(f"/v1/feed/posts/{root}/replies", json={"text": "x"}, headers=auth(stranger)).status_code == 404
    assert client.post(f"/v1/feed/posts/{root}/like", headers=auth(stranger)).status_code == 404


def test_followers_only_posts_cannot_be_reposted(client, social, make_user):
    me, ann = make_user(), make_user()
    social.follow(me.mastodon_account_id, ann.mastodon_account_id)
    sid = _post(client, ann, visibility="private")
    r = client.post(f"/v1/feed/posts/{sid}/repost", headers=auth(me))
    assert r.status_code == 400 and not social.called("reblog")


def test_blocked_either_way_hides_post_and_actions(client, social, make_user, monkeypatch):
    me, bob = make_user(), make_user()
    sid = _post(client, bob)
    fake_module(monkeypatch, "agora.modules.moderation.api", is_blocked=lambda db, a, b: {a, b} == {me.id, bob.id},
                blocked_ids=lambda db, u: set(), muted_ids=lambda db, u: set(), check_text=lambda t: (True, []),
                allow_action=lambda *a: True, teen_pair_allowed=lambda db, a, b: True,
                muted_words=lambda db, u: [], text_is_muted=lambda w, t: False)
    for path in (f"/v1/feed/posts/{sid}/like", f"/v1/feed/posts/{sid}/bookmark", f"/v1/feed/posts/{sid}/repost"):
        assert client.post(path, headers=auth(me)).status_code == 404
    assert client.post(f"/v1/feed/posts/{sid}/replies", json={"text": "hi"}, headers=auth(me)).status_code == 404
    assert client.get(f"/v1/feed/posts/{sid}", headers=auth(me)).status_code == 404
    assert not social.called("favourite")


def test_safety_check_failure_fails_closed(client, social, make_user, monkeypatch):
    me, bob = make_user(), make_user()
    sid = _post(client, bob)

    def broken(*a):
        raise RuntimeError("db down")

    fake_module(monkeypatch, "agora.modules.moderation.api", is_blocked=broken)
    with pytest.raises(RuntimeError):
        client.post(f"/v1/feed/posts/{sid}/like", headers=auth(me))
    assert not social.called("favourite")


def test_teen_pair_rule_blocks_replies(client, social, make_user, monkeypatch):
    teen, adult = make_user(), make_user()
    sid = _post(client, adult)
    fake_module(monkeypatch, "agora.modules.moderation.api", is_blocked=lambda *a: False, check_text=lambda t: (True, []),
                allow_action=lambda *a: True, teen_pair_allowed=lambda db, a, b: False)
    assert client.post(f"/v1/feed/posts/{sid}/replies", json={"text": "hi"}, headers=auth(teen)).status_code == 403


def test_delete_only_own_post(client, social, make_user):
    me, ann = make_user(), make_user()
    sid = _post(client, ann)
    assert client.delete(f"/v1/feed/posts/{sid}", headers=auth(me)).status_code == 403
    assert client.delete(f"/v1/feed/posts/{sid}", headers=auth(ann)).json() == {"deleted": True}
    assert social.get_status(sid) is None


def test_content_warning_and_direct_audience(client, social, make_user):
    me = make_user()
    sid = _post(client, me, text="spoilers inside", spoiler_text="results before review", visibility="direct")
    s = social.get_status(sid)
    assert s["spoiler_text"] == "results before review" and s["sensitive"] and s["visibility"] == "direct"
    assert client.post("/v1/feed/posts", json={"text": "", "visibility": "public"}, headers=auth(me)).status_code == 400
    assert client.post("/v1/feed/posts", json={"text": "x", "visibility": "everyone"}, headers=auth(me)).status_code == 422


def _jpeg_with_gps() -> bytes:
    img = Image.new("RGB", (64, 48), (200, 50, 120))
    exif = Image.Exif()
    exif[0x010F] = "SecretCam"  # Make
    exif[0x8825] = {1: "N", 2: (43.0, 39.0, 0.0)}  # GPSInfo: latitude
    exif[0x0112] = 6  # orientation: rotate 90
    out = io.BytesIO()
    img.save(out, "JPEG", exif=exif.tobytes(), comment=b"my-lab-name")
    return out.getvalue()


def test_photo_upload_strips_metadata_and_requires_alt(client, social, make_user):
    me = make_user()
    raw = _jpeg_with_gps()
    assert b"SecretCam" in raw
    r = client.post("/v1/feed/media", files={"file": ("IMG_home_address.jpg", raw, "image/jpeg")}, data={"alt": ""},
                    headers=auth(me))
    assert r.status_code == 400 and "ALT" in r.json()["detail"]
    r = client.post("/v1/feed/media", files={"file": ("IMG_home_address.jpg", raw, "image/jpeg")},
                    data={"alt": "A pink test card"}, headers=auth(me))
    assert r.status_code == 201, r.text
    mid = r.json()["id"]
    (args, _kw), = social.called("upload_media")
    assert args[1] == "photo.jpg"  # the member's file name never leaves Agora
    sent = social.media[mid]["data"]
    assert b"SecretCam" not in sent and b"my-lab-name" not in sent
    cleaned = Image.open(io.BytesIO(sent))
    assert not cleaned.getexif() and cleaned.size == (48, 64)  # rotated upright, then EXIF dropped
    sid = _post(client, me, text="", media_ids=[mid])
    item = client.get(f"/v1/feed/posts/{sid}", headers=auth(me)).json()["status"]
    assert item["media"][0]["description"] == "A pink test card"


def test_photo_rules(client, social, make_user):
    me, other = make_user(), make_user()
    bad = client.post("/v1/feed/media", files={"file": ("x.jpg", b"not an image", "image/jpeg")}, data={"alt": "x"},
                      headers=auth(me))
    assert bad.status_code == 400
    with pytest.raises(HTTPException):
        media.clean_image(b"\x00" * (media.MAX_BYTES + 1))
    png = io.BytesIO()
    Image.new("RGB", (4, 4)).save(png, "PNG")
    mid = client.post("/v1/feed/media", files={"file": ("a.png", png.getvalue(), "image/png")}, data={"alt": "dot"},
                      headers=auth(me)).json()["id"]
    # Someone else's photo id cannot be attached
    r = client.post("/v1/feed/posts", json={"text": "x", "media_ids": [mid]}, headers=auth(other))
    assert r.status_code == 400
    r = client.post("/v1/feed/posts", json={"text": "x", "media_ids": ["a", "b", "c", "d", "e"]}, headers=auth(me))
    assert r.status_code == 422


def test_unlinked_member_gets_clear_error(client, make_user):
    me = make_user(mastodon_account_id=None)
    assert client.post("/v1/feed/posts/x/like", headers=auth(me)).status_code == 400
    assert client.get("/v1/feed/bookmarks", headers=auth(me)).json() == {"items": [], "feed_linked": False}


def test_new_post_comes_back_as_the_author_sees_it(client, social, make_user):
    # The engine fills timelines in a background job, so the app shows the returned post at once instead of waiting.
    me = make_user("Me")
    r = client.post("/v1/feed/posts", json={"text": "fresh finding", "visibility": "unlisted", "spoiler_text": "spoilers"},
                    headers=auth(me))
    assert r.status_code == 201, r.text
    st = r.json()["status"]
    assert st["id"] == r.json()["status_id"] and st["mine"] is True and st["visibility"] == "unlisted"
    assert st["spoiler_text"] == "spoilers" and st["favourited"] is False


def test_post_still_succeeds_if_reading_it_back_fails(client, social, make_user, monkeypatch):
    me = make_user()

    def boom(*_a, **_kw):
        raise RuntimeError("engine hiccup")

    monkeypatch.setattr(social, "status_as", boom)
    r = client.post("/v1/feed/posts", json={"text": "still posted"}, headers=auth(me))
    assert r.status_code == 201 and r.json()["status"] is None and r.json()["status_id"]
