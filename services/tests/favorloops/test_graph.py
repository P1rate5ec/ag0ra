from agora.modules.favorloops import graph
from agora.modules.favorloops.graph import Node


def N(i, u, tags, cat="skill", hours=1.0, vec=(1.0, 0.0)):
    return Node(i, u, cat, frozenset(tags), hours, graph.band_for(hours), "", True, vec)


def test_three_cycle_preferred_and_deterministic():
    offers = [N("oA", "A", ["stats"]), N("oB", "B", ["latex"]), N("oC", "C", ["python"])]
    needs = [N("nA", "A", ["python"]), N("nB", "B", ["stats"]), N("nC", "C", ["latex"])]
    # A gives stats->B, B gives latex->C, C gives python->A
    e = graph.build_edges(offers, needs, lambda a, b: False)
    loops = graph.select_loops(e)
    assert len(loops) == 1 and len(loops[0].edges) == 3
    assert graph.select_loops(list(reversed(e)))[0].score == loops[0].score
    assert {x.giver for x in loops[0].edges} == {"A", "B", "C"}


def test_two_cycle_when_no_three_and_single_use():
    offers = [N("o1", "A", ["x"]), N("o2", "B", ["y"]), N("o3", "C", ["x"])]
    needs = [N("n1", "A", ["y"]), N("n2", "B", ["x"]), N("n3", "D", ["x"])]
    loops = graph.select_loops(graph.build_edges(offers, needs, lambda a, b: False))
    assert len(loops) == 1 and len(loops[0].edges) == 2
    used = [x for lp in loops for e in lp.edges for x in (e.offer, e.need)]
    assert len(used) == len(set(used))


def test_hard_constraints():
    o = N("o", "A", ["x"], hours=1)
    assert graph.edge_score(o, N("n", "B", ["x"], hours=4)) is None  # offer too small
    assert graph.edge_score(N("o", "A", ["x"], hours=10), N("n", "B", ["x"], hours=1)) is None  # band gap
    assert graph.edge_score(o, N("n", "B", ["x"], cat="compute")) is None
    assert graph.edge_score(o, N("n", "A", ["x"])) is None
    assert graph.build_edges([o], [N("n", "B", ["x"])], lambda a, b: True) == []
