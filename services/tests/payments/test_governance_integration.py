import pytest

from agora.core import groups
from agora.modules.payments import router as prouter
from agora.modules.payments.handlers import GOV_ACTION
from tests.conftest import auth

gov = pytest.importorskip("agora.modules.governance.api")


def test_real_governance_proposal(client, db, make_user):
    a, b = make_user(), make_user()
    g = groups.create_group(db, "G", a.id, [b.id])
    db.commit()
    assert prouter.charter_requires_vote(db, g.id) is True  # default charter: spending needs a vote
    r = client.post(f"/v1/payments/groups/{g.id}/plans", json={"mode": "equal", "monthly_amount_minor": 1000},
                    headers=auth(a))
    assert r.status_code == 202, r.text
    assert r.json()["proposal_id"]
    from agora.modules.governance import service

    assert GOV_ACTION in service.registered_actions()
