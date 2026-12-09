"""Production-path defects: own key counted as a shared co-author, co-author count shown to a viewer who may see
nothing of the other person, and per-pair filters starving the suggestion pool."""
from __future__ import annotations

import pytest

from agora.modules.matching import api, ranking, service
from agora.modules.matching.fingerprint import get_fingerprint
from tests.matching.fixtures import BIOLOGIST, PHYSICIST

ORCID_A, ORCID_B, ORCID_C = "0000-0001-0000-000A", "0000-0002-0000-000B", "0000-0003-0000-000C"
PAPER = {"title": "Diffusion maps", "abstract": "tracking", "doi": "10.1/x", "topics": []}


def _two(db, make_user, world, orcid_a=None, orcid_b=None):
    a, b = make_user("Ana", orcid=orcid_a), make_user("Ben", orcid=orcid_b)
    world.profiles[a.id], world.profiles[b.id] = dict(PHYSICIST), dict(BIOLOGIST)
    return a, b


def _refresh(db, *users) -> None:
    for u in users:
        api.refresh_fingerprint(db, u.id)
    db.commit()


def _shared(db, a, b) -> int:
    return ranking.features(get_fingerprint(db, a.id), get_fingerprint(db, b.id))["_n_coauthors"]


# ------------------------------------------------------------------ 1. own key is not a shared co-author


def test_pair_who_co_wrote_alone_share_no_co_author(db, make_user, world):
    a, b = _two(db, make_user, world, ORCID_A, ORCID_B)
    world.works[a.id] = [dict(PAPER, coauthor_keys=[ORCID_A, ORCID_B])]
    world.works[b.id] = [dict(PAPER, coauthor_keys=[ORCID_A, ORCID_B])]
    _refresh(db, a, b)
    assert _shared(db, a, b) == 0
    assert all("co-author" not in i["why"] for i in service.suggestions(db, a.id))
    assert ORCID_A not in get_fingerprint(db, a.id).coauthors  # own key never stored as one's own co-author
    assert ORCID_B in get_fingerprint(db, a.id).coauthors  # the other person still is (needed for other pairs)


def test_third_person_still_counts_once(db, make_user, world):
    a, b = _two(db, make_user, world, ORCID_A, ORCID_B)
    world.works[a.id] = [dict(PAPER, coauthor_keys=[ORCID_A, ORCID_B, ORCID_C])]
    world.works[b.id] = [dict(PAPER, coauthor_keys=[ORCID_A, ORCID_B, ORCID_C])]
    _refresh(db, a, b)
    assert _shared(db, a, b) == 1
    assert "you share 1 co-author" in service.suggestions(db, a.id)[0]["why"]


def test_own_key_matches_orcid_in_url_or_lower_case_form(db, make_user, world):
    a, b = _two(db, make_user, world, ORCID_A, ORCID_B)
    world.works[a.id] = [dict(PAPER, coauthor_keys=["https://orcid.org/" + ORCID_A, ORCID_B.lower()])]
    world.works[b.id] = [dict(PAPER, coauthor_keys=["https://orcid.org/" + ORCID_A, ORCID_B.lower()])]
    _refresh(db, a, b)
    assert _shared(db, a, b) == 0


def test_own_key_found_without_orcid_from_keys_on_every_work(db, make_user, world):
    """No ORCID sign-in (e.g. a Semantic Scholar or OpenAlex author id): the member's own key is the one on every
    one of their works."""
    a, b = _two(db, make_user, world)
    world.works[a.id] = [dict(PAPER, coauthor_keys=["s2:a", "s2:b", "s2:c"]),
                         dict(PAPER, doi="10.1/y", coauthor_keys=["s2:a", "s2:d"])]
    world.works[b.id] = [dict(PAPER, coauthor_keys=["s2:a", "s2:b", "s2:c"]),
                         dict(PAPER, doi="10.1/z", coauthor_keys=["s2:b", "s2:e"])]
    _refresh(db, a, b)
    assert _shared(db, a, b) == 1  # only s2:c (before the fix: a, b and c)


def test_frequent_co_author_kept_when_own_key_is_known(db, make_user, world):
    """With the ORCID found on the works, a supervisor who is on every paper still counts as a shared co-author."""
    a, b = _two(db, make_user, world, ORCID_A, ORCID_B)
    world.works[a.id] = [dict(PAPER, coauthor_keys=[ORCID_A, ORCID_C]),
                         dict(PAPER, doi="10.1/y", coauthor_keys=[ORCID_A, ORCID_C])]
    world.works[b.id] = [dict(PAPER, doi="10.1/z", coauthor_keys=[ORCID_B, ORCID_C])]
    _refresh(db, a, b)
    assert _shared(db, a, b) == 1


# ------------------------------------------------------------------ 2. co-author count respects visibility


@pytest.mark.parametrize("visible", [{}, None, {"user_id": "x", "display_name": "Ben", "bio": ""}])
def test_co_author_count_hidden_when_viewer_sees_nothing(db, make_user, world, visible):
    a, b = _two(db, make_user, world, ORCID_A, ORCID_B)
    world.works[a.id] = [dict(PAPER, coauthor_keys=[ORCID_A, ORCID_C])]
    world.works[b.id] = [dict(PAPER, doi="10.1/z", coauthor_keys=[ORCID_B, ORCID_C])]
    _refresh(db, a, b)
    fa, fb = get_fingerprint(db, a.id), get_fingerprint(db, b.id)
    feats = ranking.features(fa, fb)
    assert feats["_n_coauthors"] == 1
    assert "co-author" not in ranking.why_line(fa, fb, feats, visible)
    assert "co-author" in ranking.why_line(fa, fb, feats, BIOLOGIST)  # shown once something of theirs is visible

    world.visible[b.id] = visible
    hidden = service.suggestions(db, a.id)[0]
    world.visible.pop(b.id)
    shown = service.suggestions(db, a.id)[0]
    assert "co-author" not in hidden["why"] and "co-author" in shown["why"]
    assert hidden["score"] == shown["score"]  # the score is unchanged (see report: not decomposable by the viewer)


# ------------------------------------------------------------------ 3. per-pair filters cannot starve the result


def _crowd(db, make_user, world, n: int):
    viewer = make_user("Viewer")
    world.profiles[viewer.id] = dict(PHYSICIST)
    near = []
    for i in range(n):  # near-identical to the viewer, but each has a pending request with them
        u = make_user(f"Pending {i}")
        world.profiles[u.id] = dict(PHYSICIST)
        world.pending.add((u.id, viewer.id))
        near.append(u)
    far = make_user("Eligible")
    world.profiles[far.id] = dict(BIOLOGIST)
    _refresh(db, viewer, *near, far)
    return viewer, far


def test_filtered_neighbours_do_not_starve_suggestions(db, make_user, world):
    viewer, far = _crowd(db, make_user, world, n=1 * service.POOL_FACTOR + 10)  # fills the whole first pool
    ids = [i["user_id"] for i in service.suggestions(db, viewer.id, limit=1)]
    assert ids == [far.id]


def test_widening_is_bounded(db, make_user, world, monkeypatch):
    viewer, _far = _crowd(db, make_user, world, n=12)
    monkeypatch.setattr(service, "MAX_POOL", 8)
    calls: list[int] = []
    real = service.nearest

    def counting(*args, **kw):
        calls.append(kw["k"])
        return real(*args, **kw)

    monkeypatch.setattr(service, "nearest", counting)
    assert service.suggestions(db, viewer.id, limit=1) == []  # the eligible person is beyond the cap
    assert sum(calls) <= 8


def test_no_extra_query_when_first_pool_suffices(db, make_user, world, monkeypatch):
    viewer, far = _crowd(db, make_user, world, n=2)
    calls: list[int] = []
    real = service.nearest
    monkeypatch.setattr(service, "nearest", lambda *a, **kw: calls.append(kw["k"]) or real(*a, **kw))
    assert [i["user_id"] for i in service.suggestions(db, viewer.id, limit=1)] == [far.id]
    assert len(calls) == 1
