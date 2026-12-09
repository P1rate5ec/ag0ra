"""Adults and younger members meet only through groups: suggestions, search and collisions honour it."""
from agora.modules.matching import api, service
from tests.matching.fixtures import BIOLOGIST, PHYSICIST
from tests.moderation.teen_helpers import chosen_group


def _pair(db, make_user, world, minor_name):
    adult = make_user("Adult")
    kid = make_user(minor_name, age_checked=True, adult_confirmed=False)
    world.profiles[adult.id] = dict(PHYSICIST)
    world.profiles[kid.id] = dict(BIOLOGIST)
    for u in (adult, kid):
        api.refresh_fingerprint(db, u.id)
    db.commit()
    return adult, kid


def test_suggestions_exclude_minor_for_adult_and_adult_for_minor_until_shared_group(db, make_user, world):
    adult, kid = _pair(db, make_user, world, "Kid")
    assert [i["user_id"] for i in service.suggestions(db, adult.id)] == []
    assert [i["user_id"] for i in service.suggestions(db, kid.id)] == []
    chosen_group(db, make_user, adult, kid)  # a group the younger member chose (N2)
    assert [i["user_id"] for i in service.suggestions(db, adult.id)] == [kid.id]
    assert [i["user_id"] for i in service.suggestions(db, kid.id)] == [adult.id]


def test_two_minors_still_match(db, make_user, world):
    a = make_user("K1", age_checked=True, adult_confirmed=False)
    b = make_user("K2", age_checked=True, adult_confirmed=False)
    world.profiles[a.id], world.profiles[b.id] = dict(PHYSICIST), dict(BIOLOGIST)
    api.refresh_fingerprint(db, a.id)
    api.refresh_fingerprint(db, b.id)
    db.commit()
    assert [i["user_id"] for i in service.suggestions(db, a.id)] == [b.id]


def test_search_people_hides_minors_from_adults_and_from_viewerless_callers(db, make_user, world):
    adult, kid = _pair(db, make_user, world, "Kid")
    q = "light-sheet microscopy zebrafish"
    assert kid.id not in [h["user_id"] for h in api.search_people(db, q, exclude_user_ids=[adult.id], viewer_id=adult.id)]
    assert kid.id not in [h["user_id"] for h in api.search_people(db, q)]
    other_kid = make_user("K2", age_checked=True, adult_confirmed=False)
    assert kid.id in [h["user_id"] for h in api.search_people(db, q, viewer_id=other_kid.id)]
    chosen_group(db, make_user, adult, kid)  # a group the younger member chose (N2)
    assert kid.id in [h["user_id"] for h in api.search_people(db, q, exclude_user_ids=[adult.id], viewer_id=adult.id)]
    # a minor's search still finds adults (only suggestions are limited for them)
    assert adult.id in [h["user_id"] for h in api.search_people(db, "polymer dynamics light-sheet", viewer_id=kid.id)]
