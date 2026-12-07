from datetime import UTC, datetime, timedelta

from agora.core.models import EventLog
from agora.modules.matching import api, collision
from agora.modules.matching.models import Collision
from tests.conftest import auth
from tests.matching.fixtures import BIOLOGIST, ECONOMIST, PHYSICIST, STRING_THEORIST

NOW = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)


def _users(db, make_user, world, profiles, opt_in=True):
    out = []
    for p in profiles:
        u = make_user()
        world.profiles[u.id] = p
        api.refresh_fingerprint(db, u.id)
        if opt_in:
            collision.set_opt_in(db, u.id, True)
        out.append(u)
    db.commit()
    return out


def test_weekly_collision_picks_distant_overlapping_pair_and_notifies(db, make_user, world):
    phys, bio, string, _econ = _users(db, make_user, world, [PHYSICIST, BIOLOGIST, STRING_THEORIST, ECONOMIST])
    created = collision.run_weekly_collisions(db, NOW)
    pairs = {frozenset((c.user_a, c.user_b)) for c in created}
    assert frozenset((phys.id, bio.id)) in pairs
    assert all(frozenset((phys.id, string.id)) != p for p in pairs)  # same field is not a collision
    c = next(c for c in created if {c.user_a, c.user_b} == {phys.id, bio.id})
    assert "light-sheet microscopy" in c.bridge and c.week == "2026-W50"
    notes = [e.payload for e in db.query(EventLog).filter(EventLog.type == "notify")]
    assert {n["user_id"] for n in notes} >= {phys.id, bio.id}
    seen = [u for c in created for u in (c.user_a, c.user_b)]
    assert len(seen) == len(set(seen))  # at most one per person


def test_never_repeats_and_once_per_week(db, make_user, world):
    _phys, _bio = _users(db, make_user, world, [PHYSICIST, BIOLOGIST])
    assert len(collision.run_weekly_collisions(db, NOW)) == 1
    assert collision.run_weekly_collisions(db, NOW + timedelta(hours=1)) == []
    assert collision.run_weekly_collisions(db, NOW + timedelta(days=7)) == []
    assert db.query(Collision).count() == 1


def test_only_opted_in_unblocked_unconnected(db, make_user, world):
    phys, bio = _users(db, make_user, world, [PHYSICIST, BIOLOGIST])
    collision.set_opt_in(db, bio.id, False)
    assert collision.run_weekly_collisions(db, NOW) == []
    collision.set_opt_in(db, bio.id, True)
    world.block(phys.id, bio.id)
    assert collision.run_weekly_collisions(db, NOW) == []
    world.blocks.clear()
    world.connect(bio.id, phys.id)
    assert collision.run_weekly_collisions(db, NOW) == []


def test_routes_opt_in_and_current(client, db, make_user, world):
    phys, bio = _users(db, make_user, world, [PHYSICIST, BIOLOGIST], opt_in=False)
    r = client.get("/v1/matching/collision/current", headers=auth(phys))
    assert r.json() == {"opted_in": False, "collision": None}
    for u in (phys, bio):
        assert client.post("/v1/matching/collision/opt-in", headers=auth(u)).json() == {"opted_in": True}
    collision.run_weekly_collisions(db, NOW)
    db.commit()
    cur = client.get("/v1/matching/collision/current", headers=auth(phys)).json()
    assert cur["opted_in"] is True and cur["collision"]["user_id"] == bio.id
    assert cur["collision"]["bridge"].startswith("Physics meets biology")
    assert client.post("/v1/matching/collision/opt-out", headers=auth(phys)).json() == {"opted_in": False}
