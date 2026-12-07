from datetime import UTC, datetime, timedelta

from agora.modules.feed import ranking as r

NOW = datetime(2026, 12, 5, 12, tzinfo=UTC)


def st(i, acct="a", hours=1, text="x", **kw):
    return {"id": i, "account_id": acct, "text": text, "created_at": (NOW - timedelta(hours=hours)).isoformat(), **kw}


def test_recency_halves():
    assert abs(r.recency_signal(st(1, hours=12)["created_at"], NOW, 12) - 0.5) < 1e-6
    assert r.recency_signal(None, NOW, 12) == 0.0


def test_similarity_beats_recency_when_weighted():
    cands = [r.Candidate(st(1, "a", hours=1), False, [1.0, 0.0]), r.Candidate(st(2, "b", hours=1), False, [0.0, 1.0])]
    out = r.rank(cands, [1.0, 0.0], NOW, "me", set())
    assert [c.status["id"] for c in out] == [1, 2]


def test_fallback_to_recency_without_vector():
    cands = [r.Candidate(st(1, "a", hours=40), False, [1.0, 0.0]), r.Candidate(st(2, "b", hours=1), False, [0.0, 1.0])]
    out = r.rank(cands, None, NOW, "me", set())
    assert out[0].status["id"] == 2


def test_engagement_and_network_signals():
    hot = r.Candidate(st(1, "a", favourites=50, reblogs=10), False)
    cold = r.Candidate(st(2, "b"), False)
    out = r.rank([cold, hot], None, NOW, "me", set())
    assert out[0].status["id"] == 1
    assert r.engagement_signal({}, 20) == 0.0


def test_safety_filters():
    cands = [
        r.Candidate(st(1, "blocked"), True),
        r.Candidate(st(2, "c", visibility="private"), False),
        r.Candidate(st(3, "me"), False),
        r.Candidate(st(4, "d"), False),
        r.Candidate(st(4, "d"), False),
    ]
    out = r.rank(cands, None, NOW, "me", {"blocked"})
    assert [c.status["id"] for c in out] == [4]


def test_author_diversity():
    cands = [r.Candidate(st(i, "same", hours=i), False) for i in range(1, 4)] + [r.Candidate(st(9, "other", hours=3), False)]
    out = r.rank(cands, None, NOW, "me", set(), r.Weights(author_decay=0.1))
    assert out[1].status["id"] == 9


def test_cosine_mismatch():
    assert r.cosine([1.0], [1.0, 2.0]) == 0.0
