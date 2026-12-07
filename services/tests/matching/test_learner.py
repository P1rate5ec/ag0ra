from agora.modules.matching import ranking
from agora.modules.matching.models import Outcome


def _f(**kw):
    base = {k: 0.0 for k in ranking.FEATURES}
    base.update(kw)
    return base


def test_defaults_until_enough_outcomes():
    assert ranking.learn_weights([("save", _f(sim=0.5))] * 5) == ranking.DEFAULT_WEIGHTS


def test_learner_boosts_features_on_positive_outcomes_and_is_deterministic():
    outcomes = []
    for _ in range(15):
        outcomes.append(("save", _f(sim=0.5, cross=1.0)))
        outcomes.append(("skip", _f(sim=0.5, cross=0.0)))
    w1 = ranking.learn_weights(outcomes)
    w2 = ranking.learn_weights(list(outcomes))
    assert w1 == w2
    assert w1["cross"] > ranking.DEFAULT_WEIGHTS["cross"]
    assert w1["sim"] == ranking.DEFAULT_WEIGHTS["sim"]  # no signal: unchanged


def test_learner_penalises_features_on_bad_fit_and_clips():
    outcomes = [("fit_bad", _f(topics=1.0))] * 10 + [("fit_good", _f(topics=0.0))] * 10
    w = ranking.learn_weights(outcomes)
    assert w["topics"] < ranking.DEFAULT_WEIGHTS["topics"]
    assert w["topics"] >= ranking.DEFAULT_WEIGHTS["topics"] * ranking.MIN_MULT
    extreme = [("fit_good", _f(methods=1.0))] * 50 + [("skip", _f())] * 50
    assert ranking.learn_weights(extreme)["methods"] <= ranking.DEFAULT_WEIGHTS["methods"] * ranking.MAX_MULT


def test_retrain_persists_and_get_weights_reads(db):
    for i in range(ranking.MIN_OUTCOMES):
        good = i % 2 == 0
        db.add(Outcome(user_id="a", other_id=f"b{i}", kind="save" if good else "skip",
                       features=_f(sim=0.3, cross=1.0 if good else 0.0)))
    db.flush()
    w = ranking.retrain(db)
    assert ranking.get_weights(db) == w
    assert w["cross"] > ranking.DEFAULT_WEIGHTS["cross"]
