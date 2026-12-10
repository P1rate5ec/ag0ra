import sys
import types

from agora.core import events
from agora.core.groups import is_member
from agora.core.models import Group
from agora.modules.feed import api
from agora.modules.feed.models import FeedDeadEnd, FeedPost
from tests.conftest import auth


def fake_module(monkeypatch, name, **fns):
    mod = types.ModuleType(name)
    for k, v in fns.items():
        setattr(mod, k, v)
    monkeypatch.setitem(sys.modules, name, mod)


def test_home_enriched_and_blocks(client, db, social, make_user, monkeypatch):
    me, a, b = make_user("Me"), make_user("Ann"), make_user("Bob")
    social.post_status(a.mastodon_account_id, "ann post")
    social.post_status(b.mastodon_account_id, "bob post")
    social.follow(me.mastodon_account_id, a.mastodon_account_id)
    social.follow(me.mastodon_account_id, b.mastodon_account_id)
    items = client.get("/v1/feed/home", headers=auth(me)).json()["items"]
    assert {i["author"]["user_id"] for i in items} == {a.id, b.id}
    fake_module(monkeypatch, "agora.modules.moderation.api", blocked_ids=lambda db, u: {b.id}, is_blocked=lambda db, x, y: y == b.id)
    items = client.get("/v1/feed/home", headers=auth(me)).json()["items"]
    assert [i["author"]["user_id"] for i in items] == [a.id]


def test_event_indexes_status_and_for_you(client, db, social, make_user, monkeypatch):
    me, a, b = make_user("Me"), make_user("Ann"), make_user("Bob")
    sid1 = social.post_status(a.mastodon_account_id, "single cell rna sequencing clustering methods")
    sid2 = social.post_status(b.mastodon_account_id, "my lunch was great today")
    events.publish(db, "feed.status", {"status_id": sid1, "account_id": a.mastodon_account_id, "text": "single cell rna sequencing clustering methods",
                                       "created_at": "2026-01-01T00:00:00Z", "visibility": "public"})
    db.commit()
    assert db.query(FeedPost).filter_by(status_id=sid1).one().embedding
    from agora.core.embeddings import embed_one

    fake_module(monkeypatch, "agora.modules.matching.api", fingerprint_vector=lambda db, u: embed_one("single cell rna sequencing"))
    items = client.get("/v1/feed/for-you", headers=auth(me)).json()["items"]
    assert items[0]["id"] == sid1 and sid2 in [i["id"] for i in items]
    assert api.rank_for_you(db, me.id)[0]["id"] == sid1


def test_for_you_without_matching(client, make_user, social):
    me, a = make_user(), make_user()
    social.post_status(a.mastodon_account_id, "hello world research")
    assert len(client.get("/v1/feed/for-you", headers=auth(me)).json()["items"]) == 1


def test_follow_unfollow(client, db, social, make_user):
    me, a = make_user(), make_user()
    assert client.post(f"/v1/feed/follow/{a.id}", headers=auth(me)).status_code == 200
    assert a.mastodon_account_id in social.following(me.mastodon_account_id)
    assert client.delete(f"/v1/feed/follow/{a.id}", headers=auth(me)).status_code == 200
    assert social.following(me.mastodon_account_id) == []
    assert client.post("/v1/feed/follow/nope", headers=auth(me)).status_code == 404
    assert client.post(f"/v1/feed/follow/{a.id}", headers=auth(me, "")).status_code == 200


def test_discuss_creates_then_returns(client, db, social, chat, make_user):
    me, a = make_user(), make_user()
    sid = social.post_status(a.mastodon_account_id, "interesting claim")
    r1 = client.post(f"/v1/feed/posts/{sid}/discuss", headers=auth(a)).json()
    assert r1["created"] and chat.called("send_channel_message")
    r2 = client.post(f"/v1/feed/posts/{sid}/discuss", headers=auth(me)).json()
    assert r2["group_id"] == r1["group_id"] and not r2["created"]
    db.expire_all()
    assert is_member(db, r1["group_id"], me.id)
    home = client.get("/v1/feed/home", headers=auth(a)).json()["items"]
    assert home[0]["discuss_group_id"] == r1["group_id"]
    assert client.post("/v1/feed/posts/missing/discuss", headers=auth(me)).status_code == 404


def test_share_summary_member_only(client, db, social, make_user):
    me, other = make_user(), make_user()
    sid = social.post_status(me.mastodon_account_id, "p")
    gid = client.post(f"/v1/feed/posts/{sid}/discuss", headers=auth(me)).json()["group_id"]
    body = {"text": "Summary of our discussion"}
    assert client.post(f"/v1/feed/groups/{gid}/share-summary", json=body, headers=auth(other)).status_code == 403
    assert client.post(f"/v1/feed/groups/{gid}/share-summary", json=body, headers=auth(me)).status_code == 200
    assert social.statuses[-1]["text"] == "Summary of our discussion"
    assert social.statuses[-1]["account_id"] == me.mastodon_account_id


def test_suggestions(client, db, make_user, monkeypatch):
    me, a = make_user(), make_user("Ann")
    fake_module(monkeypatch, "agora.modules.matching.api", search_people=lambda db, t, exclude_user_ids=(), limit=20: [{"user_id": a.id, "score": 0.9, "why": "x"}])
    fake_module(monkeypatch, "agora.modules.profile.api", profile_text=lambda db, u: "bio")
    out = client.get("/v1/feed/suggestions", headers=auth(me)).json()
    assert out["people"][0]["user_id"] == a.id


def test_dead_ends_crud_search_privacy(client, db, make_user, monkeypatch):
    a, b, c = make_user(), make_user(), make_user()
    fake_module(monkeypatch, "agora.modules.requests.api", connections_of=lambda db, u: [b.id] if u == a.id else ([a.id] if u == b.id else []))
    priv = client.post("/v1/feed/dead-ends", json={"title": "CRISPR knockout failed", "body": "no editing at locus", "methods": ["CRISPR"]}, headers=auth(a)).json()
    pub = client.post("/v1/feed/dead-ends", json={"title": "Null result western blot", "methods": ["Western Blot"], "visibility": "public"}, headers=auth(a)).json()
    assert client.get(f"/v1/feed/dead-ends/{priv['id']}", headers=auth(c)).status_code == 404
    assert client.get(f"/v1/feed/dead-ends/{priv['id']}", headers=auth(b)).status_code == 200
    ids = lambda u, **p: [i["id"] for i in client.get("/v1/feed/dead-ends", params=p, headers=auth(u)).json()["items"]]
    assert ids(c) == [pub["id"]] and set(ids(b)) == {priv["id"], pub["id"]}
    assert ids(b, method="crispr") == [priv["id"]]
    assert ids(b, q="CRISPR knockout")[0] == priv["id"]
    assert client.patch(f"/v1/feed/dead-ends/{priv['id']}", json={"title": "x"}, headers=auth(b)).status_code == 403
    assert client.patch(f"/v1/feed/dead-ends/{priv['id']}", json={"visibility": "public"}, headers=auth(a)).status_code == 200
    assert client.delete(f"/v1/feed/dead-ends/{priv['id']}", headers=auth(b)).status_code == 403
    assert client.delete(f"/v1/feed/dead-ends/{priv['id']}", headers=auth(a)).status_code == 200


def test_export_and_user_deleted(db, make_user):
    a = make_user()
    api.index_status(db, {"status_id": "s1", "account_id": a.mastodon_account_id, "text": "hi there", "created_at": "2026-01-01T00:00:00Z"})
    db.add(FeedDeadEnd(author_id=a.id, title="t", body="b", methods=[], visibility="private"))
    db.flush()
    assert len(api.export_user_data(db, a.id)["posts"]) == 1
    events.publish(db, "user.deleted", {"user_id": a.id})
    assert api.export_user_data(db, a.id) == {"for_you": {"preferences": None, "signals": []}, "posts": [], "dead_ends": []}
    assert db.query(Group).count() == 0


def test_member_writes_a_post_in_agora(client, db, social, make_user):
    """LIVE-053: posting from Agora uses the member's own linked feed account and lands in the home timeline."""
    me = make_user("Me")
    r = client.post("/v1/feed/posts", json={"text": "Preprint out on fungal networks"}, headers=auth(me))
    assert r.status_code == 201, r.text
    sid = r.json()["status_id"]
    assert social.get_status(sid)["account_id"] == me.mastodon_account_id
    assert db.query(FeedPost).filter_by(status_id=sid).one()  # indexed at once (feed.status)
    assert client.post("/v1/feed/posts", json={"text": " "}, headers=auth(me)).status_code == 400


def test_post_needs_a_linked_feed(client, make_user):
    lone = make_user("Lone", mastodon_account_id=None)
    r = client.post("/v1/feed/posts", json={"text": "hello"}, headers=auth(lone))
    assert r.status_code == 400 and "connect your feed" in r.json()["detail"]


def test_home_without_linked_feed_is_an_empty_state_not_an_error(client, make_user):
    me = make_user(mastodon_account_id=None)
    for path in ("/v1/feed/home", "/v1/feed/for-you"):
        r = client.get(path, headers=auth(me))
        assert r.status_code == 200 and r.json() == {"items": [], "feed_linked": False}


def test_non_member_gets_discuss_not_group_link(client, db, social, chat, make_user, monkeypatch):
    """Review #12: post 'Discussion group' and suggested groups linked non-members to a chat they cannot open (403)."""
    me, a = make_user(), make_user()
    social.follow(me.mastodon_account_id, a.mastodon_account_id)
    sid = social.post_status(a.mastodon_account_id, "interesting claim")
    gid = client.post(f"/v1/feed/posts/{sid}/discuss", headers=auth(a)).json()["group_id"]
    home = client.get("/v1/feed/home", headers=auth(me)).json()["items"]
    assert home[0]["discuss_group_id"] is None  # web shows "Discuss", which joins first
    fake_module(monkeypatch, "agora.modules.matching.api", search_people=lambda db, t, exclude_user_ids=(), limit=20: [])
    fake_module(monkeypatch, "agora.modules.profile.api", profile_text=lambda db, u: "bio")
    groups = client.get("/v1/feed/suggestions", headers=auth(me)).json()["groups"]
    assert groups == [{"group_id": gid, "name": groups[0]["name"], "status_id": sid}]
    client.post(f"/v1/feed/posts/{sid}/discuss", headers=auth(me))
    assert client.get("/v1/feed/home", headers=auth(me)).json()["items"][0]["discuss_group_id"] == gid
