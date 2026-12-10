"""For you routes: the server switch, preferences, feedback ("show less / more"), opt-in learning from likes and
saves, the seen list, and that all of it is exported and erased with the member."""
import logging
from datetime import timedelta

import pytest

from agora.core import events
from agora.core.embeddings import embed_one
from agora.core.ids import utcnow
from agora.modules.feed import api
from agora.modules.feed.foryou import prefs
from agora.modules.feed.models import FeedPost, FeedPreference, FeedSignal
from tests.conftest import auth


def post(social, author, text, visibility="public", minutes=10) -> str:
    sid = social.post_status(author.mastodon_account_id, text, visibility)
    social.get_status(sid)["created_at"] = (utcnow() - timedelta(minutes=minutes)).isoformat()
    return sid


@pytest.fixture
def personal(monkeypatch):
    monkeypatch.setenv("AGORA_FEED_FOR_YOU", "personal")


@pytest.fixture
def me(make_user):
    return make_user("Me")


def for_you(client, user, **body):
    r = client.post("/v1/feed/for-you", json=body, headers=auth(user)) if body else client.get("/v1/feed/for-you", headers=auth(user))
    assert r.status_code == 200, r.text
    return r.json()


def test_switch_defaults_to_the_launch_ranker(client, social, make_user, me):
    post(social, make_user("A"), "hello")
    out = for_you(client, me)
    assert out["ranker"] == "classic" and "why" not in out["items"][0]
    assert client.get("/v1/feed/preferences", headers=auth(me)).json()["ranker"] == "classic"


def test_personal_mode_explains_every_item(client, social, make_user, me, personal):
    friend = make_user("Friend")
    social.follow(me.mastodon_account_id, friend.mastodon_account_id)
    post(social, friend, "hello"), post(social, make_user("B"), "hi")
    out = for_you(client, me)
    assert out["ranker"] == "personal" and out["feed_linked"] and len(out["items"]) == 2
    for item in out["items"]:
        assert set(item["why"]) == {"lead", "source", "reasons", "adjustments"}
        assert item["favourited"] is False and item["mine"] is False and item["author"]["user_id"]
    assert "dropped" not in out  # what was filtered, and why, is never returned


def test_unlinked_member_gets_the_empty_state(client, make_user, personal):
    lone = make_user(mastodon_account_id=None)
    assert for_you(client, lone) == {"items": [], "feed_linked": False}


def test_seen_list_goes_in_the_body_and_only_lowers_rank(client, social, make_user, me, personal):
    newer, older = post(social, make_user("A"), "newer", minutes=5), post(social, make_user("B"), "older", minutes=300)
    assert [i["id"] for i in for_you(client, me)["items"]] == [newer, older]
    assert [i["id"] for i in for_you(client, me, seen=[newer])["items"]] == [older, newer]
    assert client.post("/v1/feed/for-you", json={"seen": ["x"] * 301}, headers=auth(me)).status_code == 422


def test_about_lists_signals_and_what_is_never_used(client, me):
    d = client.get("/v1/feed/for-you/about", headers=auth(me)).json()
    assert [s["code"] for s in d["signals"]] == ["answers", "asks", "match", "topic", "taste", "follow", "tie", "field", "fresh", "discussion"]
    assert any("dwell" in x for x in d["never_used"])


# ---- preferences
def test_preferences_defaults_update_and_validation(client, db, me):
    got = client.get("/v1/feed/preferences", headers=auth(me)).json()
    assert got == {"home_default": "following", "personalize": True, "learn_from_activity": False, "recommendable": True,
                   "recommendable_locked": False, "ranker": "classic", "signals": {"less": 0, "more": 0, "liked": 0, "saved": 0}}
    assert db.query(FeedPreference).count() == 0  # reading creates nothing
    r = client.put("/v1/feed/preferences", json={"home_default": "for_you", "learn_from_activity": True}, headers=auth(me))
    assert r.status_code == 200 and r.json()["home_default"] == "for_you" and r.json()["learn_from_activity"] is True
    assert r.json()["personalize"] is True  # untouched fields keep their value
    assert client.put("/v1/feed/preferences", json={"home_default": "trending"}, headers=auth(me)).status_code == 422
    assert client.put("/v1/feed/preferences", json={"personalize": None}, headers=auth(me)).json()["personalize"] is True


def test_agents_cannot_change_preferences_or_give_feedback(client, social, make_user, me):
    bot = make_user("Bot", is_agent=True, owner_user_id=me.id)
    sid = post(social, make_user("A"), "hello")
    assert client.put("/v1/feed/preferences", json={"personalize": False}, headers=auth(bot)).status_code == 403
    assert client.post(f"/v1/feed/posts/{sid}/feedback", json={"kind": "less"}, headers=auth(bot)).status_code == 403
    assert client.delete("/v1/feed/signals", headers=auth(bot)).status_code == 403


def test_younger_members_posts_are_never_suggestable(client, make_user):
    kid = make_user("Kid", age_checked=True, adult_confirmed=False)
    r = client.put("/v1/feed/preferences", json={"recommendable": True}, headers=auth(kid)).json()
    assert r["recommendable"] is False and r["recommendable_locked"] is True


# ---- feedback
def test_show_less_hides_the_post_and_lowers_similar_ones(client, db, social, make_user, me, personal):
    a, b, c = make_user("A"), make_user("B"), make_user("C")
    disliked = post(social, a, "daily crypto trading signals and price charts", minutes=5)
    similar = post(social, b, "crypto trading signals and price charts today", minutes=6)
    other = post(social, c, "notes on lichen symbiosis", minutes=300)
    assert [i["id"] for i in for_you(client, me)["items"]] == [disliked, similar, other]
    r = client.post(f"/v1/feed/posts/{disliked}/feedback", json={"kind": "less"}, headers=auth(me))
    assert r.status_code == 200 and r.json() == {"status_id": disliked, "feedback": "less"}
    out = for_you(client, me)
    assert [i["id"] for i in out["items"]] == [other, similar]
    assert any(x["code"] == "less" for x in out["items"][1]["why"]["adjustments"])
    row = db.query(FeedSignal).one()
    assert (row.user_id, row.kind, row.author_user_id) == (me.id, "less", a.id)
    # undo
    assert client.delete(f"/v1/feed/posts/{disliked}/feedback", headers=auth(me)).json()["feedback"] is None
    assert [i["id"] for i in for_you(client, me)["items"]] == [disliked, similar, other]


def test_show_more_lifts_similar_posts_and_replaces_show_less(client, db, social, make_user, me, personal):
    a, b, c = make_user("A"), make_user("B"), make_user("C")
    liked = post(social, a, "lichen symbiosis field notes", minutes=400)
    similar = post(social, b, "more lichen symbiosis field notes from the coast", minutes=390)
    other = post(social, c, "conference travel tips", minutes=380)
    assert for_you(client, me)["items"][0]["id"] == other
    client.post(f"/v1/feed/posts/{liked}/feedback", json={"kind": "less"}, headers=auth(me))
    client.post(f"/v1/feed/posts/{liked}/feedback", json={"kind": "more"}, headers=auth(me))
    assert [s.kind for s in db.query(FeedSignal).all()] == ["more"]
    out = for_you(client, me)
    top = out["items"][0]
    assert top["id"] in (liked, similar) and any(x["code"] == "taste" for x in top["why"]["reasons"])
    assert out["items"][-1]["id"] == other


def test_feedback_needs_a_post_the_member_can_see(client, db, social, make_user, me):
    a = make_user("A")
    hidden = post(social, a, "followers only", "private")
    mine = post(social, me, "my own")
    assert client.post(f"/v1/feed/posts/{hidden}/feedback", json={"kind": "less"}, headers=auth(me)).status_code == 404
    assert client.post("/v1/feed/posts/nope/feedback", json={"kind": "less"}, headers=auth(me)).status_code == 404
    assert client.post(f"/v1/feed/posts/{mine}/feedback", json={"kind": "less"}, headers=auth(me)).status_code == 400
    assert client.post(f"/v1/feed/posts/{mine}/feedback", json={"kind": "boost"}, headers=auth(me)).status_code == 422
    assert db.query(FeedSignal).count() == 0


def test_feedback_is_invisible_to_the_author(client, db, social, make_user, me, chat):
    a = make_user("A")
    sid = post(social, a, "hello")
    before = len(social.calls)
    client.post(f"/v1/feed/posts/{sid}/feedback", json={"kind": "less"}, headers=auth(me))
    assert len(social.calls) == before  # nothing is written to the feed engine
    assert "for_you" in api.export_user_data(db, a.id) and api.export_user_data(db, a.id)["for_you"]["signals"] == []
    from agora.core.models import EventLog

    assert not [e for e in db.query(EventLog).all() if "feedback" in e.type or "signal" in e.type]


# ---- learning from likes and saves is opt-in
def test_likes_and_saves_are_used_only_after_opting_in(client, db, social, make_user, me, personal):
    a = make_user("A")
    sid, sid2 = post(social, a, "lichen symbiosis"), post(social, a, "more lichen")
    client.post(f"/v1/feed/posts/{sid}/like", headers=auth(me))
    client.post(f"/v1/feed/posts/{sid}/bookmark", headers=auth(me))
    assert db.query(FeedSignal).count() == 0
    client.put("/v1/feed/preferences", json={"learn_from_activity": True}, headers=auth(me))
    client.post(f"/v1/feed/posts/{sid2}/like", headers=auth(me))
    client.post(f"/v1/feed/posts/{sid2}/bookmark", headers=auth(me))
    assert sorted(s.kind for s in db.query(FeedSignal).all()) == ["liked", "saved"]
    assert db.query(FeedPost).filter_by(status_id=sid2).one().embedding is not None  # indexed so it can be compared
    client.delete(f"/v1/feed/posts/{sid2}/like", headers=auth(me))
    assert [s.kind for s in db.query(FeedSignal).all()] == ["saved"]
    client.post(f"/v1/feed/posts/{sid2}/feedback", json={"kind": "more"}, headers=auth(me))
    got = client.put("/v1/feed/preferences", json={"learn_from_activity": False}, headers=auth(me)).json()
    assert got["signals"] == {"less": 0, "more": 1, "liked": 0, "saved": 0}  # activity forgotten, explicit feedback kept


def test_private_posts_and_own_posts_are_never_learned_from(client, db, social, make_user, me):
    friend = make_user("Friend")
    social.follow(me.mastodon_account_id, friend.mastodon_account_id)
    client.put("/v1/feed/preferences", json={"learn_from_activity": True}, headers=auth(me))
    private, mine = post(social, friend, "followers only", "private"), post(social, me, "mine")
    assert client.post(f"/v1/feed/posts/{private}/like", headers=auth(me)).status_code == 200
    assert client.post(f"/v1/feed/posts/{mine}/bookmark", headers=auth(me)).status_code == 200
    assert db.query(FeedSignal).count() == 0 and db.query(FeedPost).filter_by(status_id=private).count() == 0


def test_a_failing_signal_never_breaks_a_like(client, db, social, make_user, me, monkeypatch, caplog):
    client.put("/v1/feed/preferences", json={"learn_from_activity": True}, headers=auth(me))
    sid = post(social, make_user("A"), "hello")

    def boom(*a, **k):
        raise RuntimeError("index down")

    monkeypatch.setattr("agora.modules.feed.foryou.feedback._ensure_indexed", boom)
    with caplog.at_level(logging.WARNING):
        r = client.post(f"/v1/feed/posts/{sid}/like", headers=auth(me))
    assert r.status_code == 200 and r.json()["favourited"] is True
    assert db.query(FeedSignal).count() == 0


# ---- lifecycle
def test_reset_export_and_erasure(client, db, social, make_user, me):
    a = make_user("A")
    sid = post(social, a, "hello")
    client.put("/v1/feed/preferences", json={"home_default": "for_you"}, headers=auth(me))
    client.post(f"/v1/feed/posts/{sid}/feedback", json={"kind": "more"}, headers=auth(me))
    exported = api.export_user_data(db, me.id)["for_you"]
    assert exported["preferences"]["home_default"] == "for_you"
    assert [(s["status_id"], s["kind"]) for s in exported["signals"]] == [(sid, "more")]
    assert client.delete("/v1/feed/signals", headers=auth(me)).json() == {"deleted": 1}
    client.post(f"/v1/feed/posts/{sid}/feedback", json={"kind": "less"}, headers=auth(me))
    events.publish(db, "user.deleted", {"user_id": me.id})
    db.commit()
    assert db.query(FeedSignal).count() == 0 and db.query(FeedPreference).count() == 0


def test_feedback_about_an_author_goes_when_the_author_or_the_post_goes(client, db, social, make_user, me):
    a, b = make_user("A"), make_user("B")
    sa, sb = post(social, a, "from a"), post(social, b, "from b")
    for sid in (sa, sb):
        client.post(f"/v1/feed/posts/{sid}/feedback", json={"kind": "less"}, headers=auth(me))
    assert client.delete(f"/v1/feed/posts/{sb}", headers=auth(b)).status_code == 200
    assert [s.status_id for s in db.query(FeedSignal).all()] == [sa]
    events.publish(db, "user.deleted", {"user_id": a.id})
    db.commit()
    assert db.query(FeedSignal).count() == 0


def test_signals_are_capped_and_expire(db, make_user, me):
    from agora.modules.feed.foryou.params import Params

    old = utcnow() - timedelta(days=400)
    db.add(FeedSignal(user_id=me.id, status_id="old", kind="more", created_at=old))
    for i in range(6):
        db.add(FeedSignal(user_id=me.id, status_id=f"s{i}", kind="more", created_at=utcnow() - timedelta(minutes=i)))
    db.add(FeedPost(status_id="old", account_id="x", text="t", visibility="public", embedding=embed_one("t")))
    db.flush()
    assert prefs.taste(db, me.id, False).more == []  # the only indexed one is too old to count
    prefs.prune(db, me.id, Params(signal_cap=4))
    assert sorted(s.status_id for s in db.query(FeedSignal).all()) == ["s0", "s1", "s2", "s3"]


def test_index_never_embeds_followers_only_text(db, make_user):
    a = make_user("A")
    row = api.index_status(db, {"status_id": "p1", "account_id": a.mastodon_account_id, "text": "secret result", "visibility": "private"})
    assert row.embedding is None
    assert api.index_status(db, {"status_id": "p2", "account_id": a.mastodon_account_id, "text": "open result"}).embedding is not None
