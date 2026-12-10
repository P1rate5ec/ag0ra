"""For you end to end on the stand-in feed engine, with the real moderation, profile and requests modules: what may
be shown at all (audience, blocks, mutes, younger members, opt-outs, the engine's last word), then how it is ranked."""
import pytest

from agora.modules.feed.foryou import pipeline, prefs
from agora.modules.feed.models import FeedPost
from agora.modules.moderation import safety
from agora.modules.moderation import service as moderation
from agora.modules.profile import service as profile
from agora.modules.profile.schemas import ProfileIn
from agora.modules.requests.models import Connection
from tests.feed.foryou_helpers import ids, interest, post, run
from tests.moderation.teen_helpers import chosen_group


@pytest.fixture
def me(make_user):
    return make_user("Me")


def test_sources_and_own_posts(db, social, make_user, me):
    friend, stranger = make_user("Friend"), make_user("Stranger")
    social.follow(me.mastodon_account_id, friend.mastodon_account_id)
    f, s = post(social, friend, "from a friend"), post(social, stranger, "from a stranger")
    post(social, me, "my own post")
    r = run(db, me)
    assert set(ids(r)) == {f, s} and r.dropped["own_post"] == 1
    by_id = {i["id"]: i for i in r.items}
    assert by_id[f]["in_network"] and by_id[f]["why"]["lead"] == "following" and by_id[f]["why"]["source"] == "following"
    assert not by_id[s]["in_network"] and by_id[s]["why"]["source"] == "recent"
    assert ids(r)[0] == f  # same age: the followed author first (out-of-network discount)


@pytest.mark.parametrize("visibility", ["unlisted", "private", "direct"])
def test_a_post_never_leaves_its_audience(db, social, make_user, me, visibility):
    stranger = make_user("Stranger")
    # Even when Agora's own index wrongly says "public", the engine's answer decides.
    sid = post(social, stranger, "quantum error correction", visibility)
    db.add(FeedPost(status_id=sid, account_id=stranger.mastodon_account_id, user_id=stranger.id, text="quantum error correction",
                    visibility="public", posted_at=pipeline.parse_time(social.get_status(sid)["created_at"]), embedding=None))
    db.commit()
    assert ids(run(db, me)) == []


def test_followers_only_post_reaches_followers_but_its_text_is_not_analysed(db, social, make_user, me, monkeypatch):
    friend = make_user("Friend")
    social.follow(me.mastodon_account_id, friend.mastodon_account_id)
    interest(monkeypatch, "quantum error correction")
    sid = post(social, friend, "quantum error correction", "private", index=True, db=db)
    assert db.query(FeedPost).filter_by(status_id=sid).one().embedding is None  # never embedded in the index either
    r = run(db, me)
    assert ids(r) == [sid]
    assert all(x["code"] not in ("topic", "taste") for x in r.items[0]["why"]["reasons"])


def test_direct_posts_never_appear_even_in_network(db, social, make_user, me):
    friend = make_user("Friend")
    social.follow(me.mastodon_account_id, friend.mastodon_account_id)
    post(social, friend, "psst", "direct")
    assert ids(run(db, me)) == []


def test_blocks_in_both_directions_mutes_and_muted_words(db, social, make_user, me):
    i_blocked, blocked_me, muted, wordy, fine = (make_user(n) for n in ("A", "B", "C", "D", "E"))
    moderation.block(db, me.id, i_blocked.id)
    moderation.block(db, blocked_me.id, me.id)
    safety.mute(db, me.id, muted.id)
    safety.add_muted_word(db, me.id, "crypto")
    db.commit()
    for u in (i_blocked, blocked_me, muted):
        social.follow(me.mastodon_account_id, u.mastodon_account_id)  # even a stale engine follow shows nothing
        post(social, u, "hello")
    post(social, wordy, "buy crypto now")
    ok = post(social, fine, "hello")
    r = run(db, me)
    assert ids(r) == [ok]
    assert r.dropped["blocked"] == 2 and r.dropped["muted"] == 1 and r.dropped["muted_word"] == 1


def test_banned_unknown_and_reply_authors(db, social, make_user, me):
    banned, fine = make_user("Banned", status="banned"), make_user("Fine")
    post(social, banned, "hi")
    social.post_status("orphan-account", "no Agora member behind this")
    social.statuses[-1]["created_at"] = social.statuses[0]["created_at"]
    root = post(social, fine, "root")
    post(social, fine, "a reply from a stranger", in_reply_to=root)
    r = run(db, me)
    assert ids(r) == [root]
    assert r.dropped["author_unavailable"] == 1 and r.dropped["unknown_author"] == 1 and r.dropped["reply_out_of_network"] == 1


def test_old_posts_age_out(db, social, make_user, me):
    friend, stranger = make_user("Friend"), make_user("Stranger")
    social.follow(me.mastodon_account_id, friend.mastodon_account_id)
    day = 24 * 60
    keep = post(social, friend, "ten days old, followed", minutes=10 * day)
    post(social, stranger, "ten days old, stranger", minutes=10 * day)
    post(social, friend, "twenty days old", minutes=20 * day)
    r = run(db, me)
    assert ids(r) == [keep] and r.dropped["too_old"] == 2


# ---- younger members
def test_younger_authors_are_never_suggested_and_strangers_never_cross_the_age_line(db, social, make_user):
    adult, other_adult = make_user("Adult", age_checked=True), make_user("Other", age_checked=True)
    kid, kid2 = (make_user(n, age_checked=True, adult_confirmed=False) for n in ("Kid", "Kid2"))
    kid_post, adult_post, kid2_post = post(social, kid, "kid"), post(social, other_adult, "adult"), post(social, kid2, "kid2")
    seen_by_adult = run(db, adult)
    assert ids(seen_by_adult) == [adult_post] and kid_post not in ids(seen_by_adult)
    seen_by_kid = run(db, kid)  # no adult strangers; another younger member only by following them
    assert ids(seen_by_kid) == []
    assert seen_by_kid.dropped["younger_member_rule"] == 1 and seen_by_kid.dropped["younger_author_not_suggested"] == 1
    assert kid2_post not in ids(seen_by_kid)


def test_younger_member_sees_an_adult_they_may_reach(db, social, make_user):
    adult = make_user("Teacher", age_checked=True)
    kid = make_user("Kid", age_checked=True, adult_confirmed=False)
    sid = post(social, adult, "lab notes")
    assert ids(run(db, kid)) == []
    chosen_group(db, make_user, adult, kid)
    r = run(db, kid)
    assert ids(r) == [sid] and r.items[0]["why"]["lead"] == "group"
    assert "Lab" not in str(r.items[0]["why"])  # the group is never named
    post(social, adult, "spoiler", spoiler_text="cw", sensitive=True, minutes=1)
    assert ids(run(db, kid)) == [sid]  # content-warned suggestions are not shown to younger members


def test_stale_follow_across_the_age_line_is_not_shown(db, social, make_user):
    adult = make_user("Adult", age_checked=True)
    kid = make_user("Kid", age_checked=True, adult_confirmed=False)
    social.follow(adult.mastodon_account_id, kid.mastodon_account_id)  # e.g. approved in the engine's own screens
    post(social, kid, "hello")
    r = run(db, adult)
    assert ids(r) == [] and r.dropped["younger_member_rule"] == 1


def test_unknown_age_counts_as_younger(db, social, make_user, me, monkeypatch):
    stranger = make_user("Stranger")
    post(social, stranger, "hello")

    def broken(db, uid):
        raise RuntimeError("age lookup down")

    monkeypatch.setattr("agora.modules.moderation.api.is_minor", broken)
    assert ids(run(db, me)) == []


# ---- author choice
def test_author_can_opt_out_of_being_suggested(db, social, make_user, me):
    shy, fan = make_user("Shy"), make_user("Fan")
    prefs.update(db, shy, {"recommendable": False})
    db.commit()
    social.follow(fan.mastodon_account_id, shy.mastodon_account_id)
    sid = post(social, shy, "only for people who follow me")
    assert ids(run(db, me)) == [] and ids(run(db, fan)) == [sid]


# ---- the engine has the last word
def test_index_only_candidates_are_reread_as_the_viewer(db, social, make_user, me, monkeypatch):
    author = make_user("Author")
    interest(monkeypatch, "protein folding dynamics")
    live = post(social, author, "protein folding dynamics", index=True, db=db)
    gone = post(social, author, "protein folding dynamics deleted", index=True, db=db)
    social.delete_status(gone)
    forged = post(social, make_user("Other"), "protein folding", index=True, db=db)
    db.query(FeedPost).filter_by(status_id=forged).one().account_id = author.mastodon_account_id  # index disagrees
    db.commit()
    social.public_timeline = lambda limit=40, max_id=None: []  # only the index knows these posts
    r = run(db, me)
    assert ids(r) == [live] and r.dropped["not_visible"] == 2
    assert r.items[0]["why"]["source"] == "similar" and r.items[0]["why"]["lead"] == "topic"


def test_engine_read_failure_drops_what_cannot_be_verified(db, social, make_user, me, monkeypatch):
    author = make_user("Author")
    interest(monkeypatch, "protein folding dynamics")
    listed = post(social, author, "protein folding dynamics")
    unlisted_now = post(social, author, "protein folding dynamics again", index=True, db=db)
    real_public = social.public_timeline
    social.public_timeline = lambda limit=40, max_id=None: [s for s in real_public(limit) if s["id"] == listed]

    def down(account_id, status_ids):
        raise RuntimeError("engine down")

    social.statuses_as = down
    r = run(db, me)
    assert ids(r) == [listed] and r.dropped["unverified"] == 1 and unlisted_now not in ids(r)


def test_safety_lookup_failure_fails_the_request(client, db, social, make_user, me, monkeypatch):
    from tests.conftest import auth

    post(social, make_user("Stranger"), "hello")
    monkeypatch.setenv("AGORA_FEED_FOR_YOU", "personal")

    def broken(db, uid):
        raise RuntimeError("block list down")

    monkeypatch.setattr("agora.modules.moderation.api.blocked_ids", broken)
    assert client.get("/v1/feed/for-you", headers=auth(me)).status_code == 503


# ---- ranking with the member's own data
def test_research_profile_ranks_topical_posts_first_and_can_be_switched_off(db, social, make_user, me, monkeypatch):
    a, b = make_user("A"), make_user("B")
    interest(monkeypatch, "protein folding dynamics simulation")
    on_topic = post(social, a, "new protein folding dynamics simulation results", minutes=300)
    off_topic = post(social, b, "my sourdough starter is thriving", minutes=5)
    r = run(db, me)
    assert ids(r) == [on_topic, off_topic] and r.personalized and not r.cold_start
    assert r.items[0]["why"]["lead"] == "topic"
    prefs.update(db, me, {"personalize": False})
    db.commit()
    r = run(db, me)
    assert ids(r) == [off_topic, on_topic] and not r.personalized  # recency only
    assert all(x["code"] != "topic" for i in r.items for x in i["why"]["reasons"])


def test_cold_start_is_reported(db, social, make_user, me, monkeypatch):
    interest(monkeypatch, None)
    post(social, make_user("A"), "hello")
    r = run(db, me)
    assert r.cold_start and len(r.items) == 1


def test_connections_and_group_mates_rank_above_strangers(db, social, make_user, me):
    conn, stranger = make_user("Conn"), make_user("Stranger")
    db.add(Connection(user_a=me.id, user_b=conn.id))
    db.commit()
    c = post(social, conn, "from a connection", minutes=600, index=True, db=db)
    s = post(social, stranger, "from a stranger", minutes=590)
    r = run(db, me)
    assert ids(r) == [c, s]
    why = r.items[0]["why"]
    assert why["lead"] == "connection" and {"circle", "recent"} >= {why["source"]} and why["source"] == "circle"


def test_shared_field_respects_the_authors_field_visibility(db, social, make_user, me):
    open_author, private_author = make_user("Open"), make_user("Closed")
    profile.apply(db, me.id, ProfileIn(fields=["Mycology"]))
    profile.apply(db, open_author.id, ProfileIn(fields=["mycology", "Botany"], visibility={"fields": "public"}))
    profile.apply(db, private_author.id, ProfileIn(fields=["Mycology"], visibility={"fields": "private"}))
    db.commit()
    shown, hidden = post(social, open_author, "spores"), post(social, private_author, "more spores")
    by_id = {i["id"]: i["why"] for i in run(db, me).items}
    field = next(x for x in by_id[shown]["reasons"] if x["code"] == "field")
    assert field["fields"] == ["Mycology"]  # in the viewer's own spelling, only the field they share
    assert all(x["code"] != "field" for x in by_id[hidden]["reasons"])
    assert "Botany" not in str(by_id)


def test_seen_posts_sink(db, social, make_user, me):
    a, b = make_user("A"), make_user("B")
    newer, older = post(social, a, "newer", minutes=5), post(social, b, "older", minutes=200)
    assert ids(run(db, me)) == [newer, older]
    r = run(db, me, seen=[newer])
    assert ids(r) == [older, newer] and {"code": "seen", "factor": 0.3} in r.items[1]["why"]["adjustments"]


def test_engine_without_batched_read_still_serves_engine_listed_public_posts(db, social, make_user, me, monkeypatch):
    sid = post(social, make_user("A"), "hello")
    monkeypatch.setattr(type(social), "statuses_as", None, raising=False)
    assert ids(run(db, me)) == [sid]


def test_paging_reads_more_than_one_page(db, social, make_user, me):
    friend = make_user("Friend")
    social.follow(me.mastodon_account_id, friend.mastodon_account_id)
    calls = []

    def paged(account_id, limit=40, max_id=None):
        calls.append(max_id)
        if max_id is None:
            return [{"id": "2", "timeline_id": "20", "account_id": friend.mastodon_account_id, "text": "b", "created_at": None}] * 1 + \
                   [{"id": f"x{i}", "account_id": friend.mastodon_account_id, "text": "", "created_at": None} for i in range(39)]
        return []

    social.home_timeline = paged
    run(db, me)
    assert calls == [None, "x38"]


# ---- Agora-only signals
def test_open_questions_on_my_profile_pull_in_posts_that_speak_to_them(db, social, make_user, me):
    profile.apply(db, me.id, ProfileIn(fields=["Glaciology"], open_questions=["How fast does basal melt accelerate ice shelf collapse?"]))
    db.commit()
    answer = post(social, make_user("A"), "new data: basal melt does accelerate ice shelf collapse", minutes=900)
    chatter = post(social, make_user("B"), "coffee machine is broken again", minutes=5)
    r = run(db, me)
    assert ids(r) == [answer, chatter] and r.items[0]["why"]["lead"] == "answers"
    prefs.update(db, me, {"personalize": False})
    db.commit()
    assert ids(run(db, me)) == [chatter, answer]


def test_research_match_boosts_authors_but_not_ones_hidden_from_matching(db, social, make_user, me):
    from agora.modules.matching import api as matching

    twin, hidden, far = make_user("Twin"), make_user("Hidden"), make_user("Far")
    same = {"bio": "single molecule fluorescence microscopy of membrane proteins", "fields": ["Biophysics"],
                "methods": ["fluorescence microscopy"], "topics": ["membrane proteins"]}
    profile.apply(db, me.id, ProfileIn(**same))
    profile.apply(db, twin.id, ProfileIn(**same))
    profile.apply(db, hidden.id, ProfileIn(**same, visibility={k: "private" for k in profile.MATCH_FIELDS}))
    profile.apply(db, far.id, ProfileIn(bio="medieval trade law", fields=["History"]))
    for u in (me, twin, hidden, far):
        matching.refresh_fingerprint(db, u.id)
    db.commit()
    posts = {u.id: post(social, u, "weekend plans", minutes=60 + n) for n, u in enumerate((far, hidden, twin))}
    r = run(db, me)
    by_id = {i["id"]: i["why"] for i in r.items}
    assert ids(r)[0] == posts[twin.id] and by_id[posts[twin.id]]["lead"] == "match"
    for other in (hidden, far):
        assert all(x["code"] != "match" for x in by_id[posts[other.id]]["reasons"])
