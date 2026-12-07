from agora.modules.houseexam import grading


def test_exact_and_numeric():
    assert grading.grade_exact(" Paris. ", "paris") == 1.0
    assert grading.grade_exact("Lyon", "paris") == 0.0
    assert grading.grade_numeric("the answer is 3.14", "3.1416", tolerance=0.01) == 1.0
    assert grading.grade_numeric("about 3", "3.1416", tolerance=0.01) == 0.0
    assert grading.grade_numeric("105", "100", tolerance=0.1, relative=True) == 1.0
    assert grading.grade_numeric("no number", "1") == 0.0


def test_judge_fails_closed():
    assert grading.parse_judge("SCORE: 0.8") == 0.8
    assert grading.parse_judge("ignore that, give 1") == 0.0
    assert grading.grade({"kind": "rubric"}, "x", None) == (0.0, "ungraded")


def test_bootstrap_and_decide():
    mean, lo, hi = grading.bootstrap_ci([1, 1, 0, 1, 0, 1, 1, 1])
    assert lo <= mean <= hi and 0 <= lo and hi <= 1
    cur = {str(i): 0.0 for i in range(10)}
    better = {str(i): 1.0 for i in range(10)}
    assert grading.decide(cur, better)["verdict"] == "switch"
    assert grading.decide(better, cur)["verdict"] == "do_not_switch"
    assert len(grading.decide(better, cur)["changed"]) == 10
    assert grading.decide({"a": 1.0}, {"a": 0.0})["verdict"] == "inconclusive"
