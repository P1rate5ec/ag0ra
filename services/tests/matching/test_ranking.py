from agora.modules.matching import api, ranking, service
from agora.modules.matching.fingerprint import get_fingerprint
from tests.matching.fixtures import BIOLOGIST, ECONOMIST, PHYSICIST, STRING_THEORIST


def _people(db, make_user, world, **profiles):
    users = {}
    for name, prof in profiles.items():
        u = make_user(name)
        world.profiles[u.id] = dict(prof)
        users[name] = u
    for u in users.values():
        api.refresh_fingerprint(db, u.id)
    db.commit()
    return users


def test_cross_field_imaging_match_outranks_same_field_weak_match(db, make_user, world):
    u = _people(db, make_user, world, phys=PHYSICIST, bio=BIOLOGIST, string=STRING_THEORIST, econ=ECONOMIST)
    items = service.suggestions(db, u["phys"].id)
    ids = [i["user_id"] for i in items]
    assert ids[0] == u["bio"].id
    assert ids.index(u["bio"].id) < ids.index(u["string"].id)
    top = items[0]
    assert top["cross_field"] is True
    assert "light-sheet microscopy" in top["why"]
    assert top["why"].startswith("You both use")


def test_cross_field_boost_is_configurable(db, make_user, world):
    u = _people(db, make_user, world, phys=PHYSICIST, bio=BIOLOGIST)
    a, b = get_fingerprint(db, u["phys"].id), get_fingerprint(db, u["bio"].id)
    feats = ranking.features(a, b)
    assert feats["cross"] == 1.0
    w0 = dict(ranking.DEFAULT_WEIGHTS, cross=0.0)
    w1 = dict(ranking.DEFAULT_WEIGHTS, cross=1.0)
    assert ranking.score(feats, w1) > ranking.score(feats, w0)


def test_why_line_uses_only_data(db, make_user, world):
    u = _people(db, make_user, world, phys=PHYSICIST, econ=ECONOMIST)
    a, b = get_fingerprint(db, u["phys"].id), get_fingerprint(db, u["econ"].id)
    why = ranking.why_line(a, b, ranking.features(a, b), ECONOMIST)
    for word in why.lower().replace(":", " ").replace(";", " ").split():
        assert word in {"similar", "research", "profile", "language", "a", "bridge", "between", "and", "physics",
                        "economics"} or word.strip(",") in (a.keywords + b.keywords)


def test_why_line_respects_visibility(db, make_user, world):
    u = _people(db, make_user, world, phys=PHYSICIST, bio=BIOLOGIST)
    world.visible[u["bio"].id] = {"methods": [], "fields": ["Biology"]}
    items = service.suggestions(db, u["phys"].id)
    assert "light-sheet" not in items[0]["why"]
    assert "zebrafish" not in items[0]["why"]
    world.visible[u["bio"].id] = {"methods": [], "fields": []}
    items = service.suggestions(db, u["phys"].id)
    assert items[0]["fields"] == [] and "biology" not in items[0]["why"].lower()


def test_hard_rules_filter(db, make_user, world):
    agent_bio = dict(BIOLOGIST)
    u = _people(db, make_user, world, phys=PHYSICIST, bio=BIOLOGIST, string=STRING_THEORIST, econ=ECONOMIST)
    bot = make_user("bot", is_agent=True)
    world.profiles[bot.id] = agent_bio
    api.refresh_fingerprint(db, bot.id)
    banned = make_user("banned", status="banned")
    world.profiles[banned.id] = agent_bio
    api.refresh_fingerprint(db, banned.id)

    world.block(u["bio"].id, u["phys"].id)  # blocked by the other side
    world.connect(u["phys"].id, u["string"].id)
    world.pending.add((u["econ"].id, u["phys"].id))
    assert u["econ"].id not in [i["user_id"] for i in service.suggestions(db, u["phys"].id)]
    world.pending.clear()
    service.skip(db, u["phys"].id, u["econ"].id)
    ids = [i["user_id"] for i in service.suggestions(db, u["phys"].id)]
    assert ids == []
    assert get_fingerprint(db, bot.id) is None


def test_goal_and_language_rules():
    assert ranking.goals_compatible(["mentor"], ["mentee"])
    assert not ranking.goals_compatible(["mentor"], ["mentor"])
    assert ranking.goals_compatible(["co-author"], ["co-author", "study group"])
    assert ranking.goals_compatible([], ["mentor"])
    assert not ranking.languages_compatible(["en"], ["fr"])
    assert ranking.languages_compatible(["en", "fr"], ["fr"])


def test_language_mismatch_excluded(db, make_user, world):
    fr_bio = dict(BIOLOGIST, languages=["fr"])
    u = _people(db, make_user, world, phys=PHYSICIST, bio=fr_bio)
    assert service.suggestions(db, u["phys"].id) == []


def test_works_feed_fields_topics_and_coauthors(db, make_user, world):
    u = _people(db, make_user, world, phys=PHYSICIST, bio=BIOLOGIST)
    work = {"title": "Diffusion maps", "abstract": "tracking", "topics": [{"name": "Cell Imaging", "field": "Biophysics"}],
            "coauthor_keys": ["orcid:1", "orcid:2"]}
    world.works[u["phys"].id] = [work]
    world.works[u["bio"].id] = [dict(work, coauthor_keys=["orcid:2"])]
    api.refresh_fingerprint(db, u["phys"].id)
    api.refresh_fingerprint(db, u["bio"].id)
    assert api.fields_of(db, u["phys"].id) == {"physics", "biophysics"}
    items = service.suggestions(db, u["phys"].id)
    assert "co-author" in items[0]["why"]


def test_cold_start_no_profile_returns_empty(db, make_user, world):
    lonely = make_user("lonely")
    assert service.suggestions(db, lonely.id) == []


def test_search_people_and_similarity(db, make_user, world):
    u = _people(db, make_user, world, phys=PHYSICIST, bio=BIOLOGIST, econ=ECONOMIST)
    res = api.search_people(db, "someone who knows light-sheet microscopy", exclude_user_ids=[u["phys"].id])
    assert res[0]["user_id"] == u["bio"].id
    assert "light-sheet microscopy" in res[0]["why"]
    assert all(r["user_id"] != u["phys"].id for r in res)
    assert api.similarity(db, u["phys"].id, u["bio"].id) > api.similarity(db, u["phys"].id, u["econ"].id)
    assert api.fingerprint_vector(db, "nobody") is None
    assert api.search_people(db, "  ") == []
