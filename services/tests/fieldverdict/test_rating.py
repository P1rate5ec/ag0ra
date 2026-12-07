from agora.modules.fieldverdict import rating


def test_bt_orders_models():
    votes = [("a", "b", 1.0)] * 8 + [("a", "b", 0.0)] * 2 + [("b", "c", 1.0)] * 8 + [("b", "c", 0.0)] * 2
    s = rating.fit(votes)
    assert s["a"] > s["b"] > s["c"]
    ci = rating.bootstrap(votes, n=50)
    assert ci["a"][0] <= s["a"] + 1 and ci["a"][1] >= s["a"] - 1


def test_bt_handles_unbeaten_and_ties():
    s = rating.fit([("a", "b", 1.0)] * 5)
    assert all(abs(v) < 5000 for v in s.values()) and s["a"] > s["b"]
    t = rating.fit([("a", "b", 0.5)] * 6)
    assert abs(t["a"] - t["b"]) < 1e-6
    assert rating.fit([]) == {}
