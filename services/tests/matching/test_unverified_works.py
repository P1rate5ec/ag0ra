"""H1: unverified works (identity claims, typed DOIs, non-ORCID sources) feed only the member's own vector, never
co-authors, topics, fields or keywords that other members are shown as fact. H2: removals rebuild the fingerprint.
Also: integrations' own author keys replace the own-key heuristic where known."""
from __future__ import annotations

from agora.core import events
from agora.modules.matching import api, deps, ranking, service
from agora.modules.matching.fingerprint import get_fingerprint, own_keys
from tests.matching.fixtures import BIOLOGIST, PHYSICIST

ORCID_A, ORCID_B, ORCID_C = "0000-0001-0000-000A", "0000-0002-0000-000B", "0000-0003-0000-000C"


def work(doi, keys=(), unverified=True, topic="cryo-em", field="Structural Biology", abstract="tracking"):
    return {"title": f"Paper {doi}", "abstract": abstract, "doi": doi, "coauthor_keys": list(keys),
            "topics": [{"name": topic, "field": field}], "unverified": unverified}


def _two(make_user, world):
    a, b = make_user("Ana", orcid=ORCID_A), make_user("Ben", orcid=ORCID_B)
    world.profiles[a.id], world.profiles[b.id] = dict(PHYSICIST), dict(BIOLOGIST)
    return a, b


def _refresh(db, *users):
    for u in users:
        api.refresh_fingerprint(db, u.id)
    db.commit()


def test_unverified_works_give_no_coauthors_labels_or_keywords(db, make_user, world):
    a, b = _two(make_user, world)
    world.works[a.id] = [work("10.1/x", [ORCID_C, "A77"], abstract="zygomorphic quasicrystal")]  # a claim
    world.works[b.id] = [work("10.1/y", [ORCID_C, "A77"], unverified=False, abstract="zygomorphic quasicrystal")]
    _refresh(db, a, b)
    fa = get_fingerprint(db, a.id)
    assert fa.coauthors == [] and "cryo-em" not in fa.topics and "structural biology" not in fa.fields
    assert "zygomorphic" not in fa.keywords and fa.n_works == 1 and fa.vector is not None
    feats = ranking.features(get_fingerprint(db, b.id), fa)
    assert feats["_n_coauthors"] == 0 and feats["coauthors"] == 0
    for item in service.suggestions(db, b.id) + service.suggestions(db, a.id):
        assert "co-author" not in item["why"] and "cryo-em" not in item["why"] and "zygomorphic" not in item["why"]


def test_a_claim_alone_still_gives_a_newcomer_a_vector(db, make_user, world):
    a = make_user("New")
    world.works[a.id] = [work("10.1/x", ["A1", "A2"])]
    _refresh(db, a)
    fp = get_fingerprint(db, a.id)
    assert fp.vector is not None and fp.coauthors == [] and fp.topics == [] and fp.fields == []


def test_verified_works_still_count(db, make_user, world):
    a, b = _two(make_user, world)
    world.works[a.id] = [work("10.1/x", [ORCID_A, ORCID_C], unverified=False)]
    world.works[b.id] = [work("10.1/z", [ORCID_B, ORCID_C], unverified=False)]
    _refresh(db, a, b)
    assert "you share 1 co-author" in service.suggestions(db, a.id)[0]["why"]
    assert "cryo-em" in get_fingerprint(db, a.id).topics


def test_deps_fail_closed_on_a_missing_flag(monkeypatch, db):
    from agora.modules.integrations import api as integ

    monkeypatch.setattr(integ, "works_for", lambda db, uid: [{"title": "t"}, {"title": "u", "unverified": False},
                                                              {"title": "v", "unverified": None}])
    assert [w["unverified"] for w in deps.works_for(db, "u1")] == [True, False, True]


def test_known_own_keys_replace_the_heuristic(db, make_user, world, monkeypatch):
    """Without integrations' keys, a key on every work is taken for the member's own (and a supervisor on every
    paper with it). With them, only the member's real key is dropped."""
    works = [{"coauthor_keys": ["s2:me", "s2:boss", "s2:x"]}, {"coauthor_keys": ["s2:me", "s2:boss", "s2:y"]}]
    assert own_keys(None, works) == {"s2:me", "s2:boss"}
    assert own_keys(None, works, {"S2:ME"}) == {"s2:me"}
    a = make_user("Solo")
    world.profiles[a.id] = dict(PHYSICIST)
    world.works[a.id] = [dict(work(f"10.1/{i}", w["coauthor_keys"], unverified=False)) for i, w in enumerate(works)]
    monkeypatch.setattr(deps, "own_author_keys", lambda db, uid: {"s2:me"})
    _refresh(db, a)
    assert sorted(get_fingerprint(db, a.id).coauthors) == ["s2:boss", "s2:x", "s2:y"]
    monkeypatch.setattr(deps, "own_author_keys", lambda db, uid: None)  # integrations unavailable: heuristic
    _refresh(db, a)
    assert sorted(get_fingerprint(db, a.id).coauthors) == ["s2:x", "s2:y"]


def test_removed_event_rebuilds_the_fingerprint(db, make_user, world):
    a, _ = _two(make_user, world)
    world.works[a.id] = [work("10.1/x", [ORCID_C], unverified=False)]
    _refresh(db, a)
    assert get_fingerprint(db, a.id).n_works == 1
    world.works[a.id] = []
    events.publish(db, "integrations.removed", {"user_id": a.id, "source": "openalex", "count": 1})
    db.commit()
    fp = get_fingerprint(db, a.id)
    assert fp.n_works == 0 and fp.coauthors == [] and "cryo-em" not in fp.topics
