"""Pure For you scoring and selection (no database, no engine)."""
from datetime import UTC, datetime, timedelta

import pytest

from agora.modules.feed.foryou import explain
from agora.modules.feed.foryou import scoring as sc
from agora.modules.feed.foryou.params import DEFAULT, Params, describe

NOW = datetime(2026, 12, 9, 12, tzinfo=UTC)
A, B, C = [1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]


def cand(i, acct="a", hours=1.0, emb=None, **kw):
    status = {"id": str(i), "account_id": acct, "text": "t", "visibility": kw.pop("visibility", "public"),
              "created_at": (NOW - timedelta(hours=hours)).isoformat(), **kw.pop("status", {})}
    return sc.Candidate(status=status, embedding=emb, **kw)


def ranked(cands, taste=None, limit=40, p=DEFAULT):
    emb = sc.score(cands, taste or sc.Taste(), NOW, p)
    return [c.sid for c in sc.pick(cands, emb, limit, p)]


def test_author_diversity_formula_matches_x():
    assert sc.diversity_multiplier(0.5, 0.25, 0) == 1.0
    assert sc.diversity_multiplier(0.5, 0.25, 1) == pytest.approx(0.625)
    assert sc.diversity_multiplier(0.5, 0.25, 50) == pytest.approx(0.25)


def test_topic_match_ranks_first_and_is_explained():
    near, far = cand(1, "a", emb=A), cand(2, "b", emb=B)
    assert ranked([far, near], sc.Taste(interest=A)) == ["1", "2"]
    w = explain.why(near)
    assert w["lead"] == "topic" and w["reasons"][0]["code"] == "topic"
    assert far.signals["topic"] == 0.0


def test_followers_only_text_is_never_compared():
    private = cand(1, "a", emb=A, visibility="private", follows_author=True)
    sc.score([private], sc.Taste(interest=A, more=[A], less=[A]), NOW)
    assert private.signals["topic"] == 0.0 and private.signals["taste"] == 0.0 and "less" not in private.multipliers


def test_out_of_network_is_discounted_not_hidden():
    followed, stranger = cand(1, "a", follows_author=True), cand(2, "b")
    assert ranked([stranger, followed]) == ["1", "2"]
    assert stranger.multipliers == {"out_of_network": DEFAULT.out_of_network} and "out_of_network" not in followed.multipliers


def test_one_author_cannot_fill_the_feed():
    mine = [cand(i, "loud", hours=0.1 * i) for i in range(1, 5)]
    other = cand(9, "quiet", hours=3)
    order = ranked([*mine, other])
    assert order.index("9") == 1  # second, ahead of the loud author's 2nd, 3rd and 4th posts
    assert mine[1].multipliers["author_repeat"] == pytest.approx(0.625)


def test_same_topic_twice_ranks_lower():
    a1, a2, b = cand(1, "x", emb=A), cand(2, "y", emb=A), cand(3, "z", emb=B, hours=1.5)
    order = ranked([a1, a2, b], sc.Taste(interest=[1.0, 0.9, 0.0]))
    assert order[0] in ("1", "2") and order[1] == "3"
    assert {a1.multipliers.get("redundancy"), a2.multipliers.get("redundancy")} == {None, 1.0 - DEFAULT.redundancy_strength}


def test_one_post_per_conversation():
    parent = cand(1, "a", follows_author=True)
    reply = cand(2, "b", follows_author=True, status={"in_reply_to_id": "1"})
    sibling = cand(3, "c", follows_author=True, status={"in_reply_to_id": "1"})
    assert len(ranked([parent, reply, sibling])) == 1


def test_show_less_lowers_similar_posts_and_the_author():
    like_it, other = cand(1, "a", emb=A), cand(2, "b", emb=B)
    assert ranked([like_it, other], sc.Taste(interest=A)) == ["1", "2"]
    like_it, other = cand(1, "a", emb=A), cand(2, "b", emb=B)
    assert ranked([like_it, other], sc.Taste(interest=A, less=[A])) == ["2", "1"]
    assert like_it.multipliers["less"] == pytest.approx(1 - DEFAULT.less_strength)
    by_author = cand(3, "a", author_user_id="u1")
    sc.score([by_author], sc.Taste(less_authors={"u1": 1}), NOW)
    assert by_author.multipliers["less"] == pytest.approx(DEFAULT.less_author_decay)
    sc.score([by_author], sc.Taste(less_authors={"u1": 50}), NOW)
    assert by_author.multipliers["less"] == pytest.approx(DEFAULT.less_author_floor)


def test_taste_uses_the_closest_posts_not_an_average_of_everything():
    c = cand(1, "a", emb=A)
    sc.score([c], sc.Taste(more=[A, B, C, B, C]), NOW, Params(taste_top=1))
    assert c.signals["taste"] == pytest.approx(1.0)
    sc.score([c], sc.Taste(more=[A, B, C]), NOW, Params(taste_top=3))
    assert c.signals["taste"] == pytest.approx(1 / 3)


def test_seen_posts_rank_lower():
    seen, new = cand(1, "a", seen=True), cand(2, "b", hours=5)
    assert ranked([seen, new]) == ["2", "1"]


def test_fresh_and_discussion_signals():
    assert sc.fresh_signal((NOW - timedelta(hours=24)).isoformat(), NOW, 24) == pytest.approx(0.5)
    assert sc.fresh_signal("nonsense", NOW, 24) == 0.0
    assert sc.discussion_signal({}, 30) == 0.0
    assert sc.discussion_signal({"replies": 10**9}, 30) == 1.0
    assert sc.discussion_signal({"replies": "x", "favourites": -5}, 30) == 0.0
    assert sc.discussion_signal({"replies": 1}, 30) > sc.discussion_signal({"favourites": 1}, 30)


def test_ties_and_shared_fields():
    conn = cand(1, "a", connected=True)
    mate = cand(2, "b", group_mate=True)
    field = cand(3, "c", shared_fields=["Mycology"])
    sc.score([conn, mate, field], sc.Taste(), NOW)
    assert conn.signals["tie"] == DEFAULT.tie_connection and mate.signals["tie"] == DEFAULT.tie_group
    assert explain.why(conn)["lead"] == "connection" and explain.why(mate)["lead"] == "group"
    w = explain.why(field)
    assert {"code": "field", "share": w["reasons"][[r["code"] for r in w["reasons"]].index("field")]["share"],
            "fields": ["Mycology"]} in w["reasons"]


def test_explanation_is_small_and_carries_no_vectors():
    c = cand(1, "a", emb=A, follows_author=True, sources={"following", "recent"})
    sc.score([c], sc.Taste(interest=A), NOW)
    w = explain.why(c)
    assert set(w) == {"lead", "source", "reasons", "adjustments"} and w["source"] == "following" and w["lead"] == "following"
    assert len(w["reasons"]) <= explain.MAX_REASONS and all(set(r) <= {"code", "share", "fields", "tie"} for r in w["reasons"])
    assert sum(r["share"] for r in w["reasons"]) <= 1.01


def test_deterministic_and_empty():
    cands = [cand(i, f"a{i}", hours=1) for i in range(6)]
    first = ranked(cands)
    assert first == ranked([cand(i, f"a{i}", hours=1) for i in reversed(range(6))])
    assert ranked([]) == [] and ranked(cands, limit=0) == []


def test_mismatched_vectors_are_ignored():
    c = cand(1, "a", emb=[1.0, 0.0])
    sc.score([c], sc.Taste(interest=A), NOW)
    assert c.signals["topic"] == 0.0


def test_describe_lists_every_signal_with_its_weight():
    d = describe()
    assert {s["code"]: s["weight"] for s in d["signals"]} == DEFAULT.weights()
    assert d["never_used"] and {a["code"] for a in d["adjustments"]} == {"out_of_network", "author_repeat", "redundancy", "seen", "less"}


# ---- Agora-only signals
def test_post_that_speaks_to_an_open_question_leads():
    answer, plain = cand(1, "a", emb=B, hours=30), cand(2, "b", emb=C, hours=1)
    assert ranked([plain, answer], sc.Taste(questions=[B])) == ["1", "2"]  # despite being a day older
    sc.score([answer], sc.Taste(questions=[A, B]), NOW)
    assert answer.signals["answers"] == pytest.approx(1.0) and explain.why(answer)["lead"] == "answers"


def test_question_in_your_area_gets_the_asks_signal():
    q = cand(1, "a", emb=A, status={"text": "Has anyone calibrated this sensor?"})
    statement = cand(2, "b", emb=A, status={"text": "We calibrated this sensor."})
    off_topic_q = cand(3, "c", emb=B, status={"text": "Lunch?"})
    assert ranked([statement, q, off_topic_q], sc.Taste(interest=A))[0] == "1"
    assert q.signals["asks"] == pytest.approx(1.0) and statement.signals["asks"] == 0.0 and off_topic_q.signals["asks"] == 0.0


@pytest.mark.parametrize("text,expected", [
    ("Why?", True), ("see https://example.org/a?b=1", False), ("see https://example.org/a?b=1 any thoughts?", True),
    ("なぜ？", True), ("", False), (None, False),
])
def test_is_question(text, expected):
    assert sc.is_question(text) is expected


def test_research_match_signal_and_lead():
    strong, weak = cand(1, "a", match=0.8), cand(2, "b", match=0.01)
    assert ranked([weak, strong]) == ["1", "2"]
    assert strong.signals["match"] == 0.8 and weak.signals["match"] == 0.0
    assert explain.why(strong)["lead"] == "match" and explain.why(weak)["lead"] == "recent"
