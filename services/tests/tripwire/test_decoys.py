from sqlalchemy import select

from agora.core import groups
from agora.modules.tripwire import api
from agora.modules.tripwire.models import TripwireHit
from tests.conftest import auth


def test_decoy_group_join_records_hit(client, db, make_user):
    admin, intruder, other = make_user("Admin", is_admin=True), make_user("I"), make_user("O")
    decoy = groups.create_group(db, "Unpublished CRISPR results", admin.id, [])
    real = groups.create_group(db, "Real", other.id, [])
    db.commit()
    r = client.put(f"/v1/tripwire/decoy-groups/{decoy.id}", json={"label": "canary 1"}, headers=auth(admin))
    assert r.status_code == 200
    assert client.put(f"/v1/tripwire/decoy-groups/{decoy.id}", json={}, headers=auth(intruder)).status_code == 403
    assert api.is_decoy_group(db, decoy.id) and not api.is_decoy_group(db, real.id)
    groups.add_member(db, real.id, intruder.id)
    assert db.execute(select(TripwireHit)).scalars().all() == []
    groups.add_member(db, decoy.id, intruder.id)
    hits = db.execute(select(TripwireHit)).scalars().all()
    assert len(hits) == 1 and hits[0].decoy_group_id == decoy.id and hits[0].actor_user_id == intruder.id
    assert api.record_decoy_access(db, decoy.id, "export", {"user_id": intruder.id, "path": "/v1/x"})
    assert not api.record_decoy_access(db, real.id, "export", {})
    assert not api.switch_on(db, "exports")  # decoy hits alert only; no automatic freeze
