import pytest

from agora.core import groups
from agora.modules.publishing import clients


@pytest.fixture(autouse=True)
def _fake_clients():
    z, o, d = clients.FakeZenodo(), clients.FakeOrcid(), clients.FakeDoi()
    clients.set_clients(zenodo=z, orcid=o, doi=d)
    yield type("C", (), {"zenodo": z, "orcid": o, "doi": d})
    clients.set_clients()


@pytest.fixture
def world(db, make_user):
    """Group of three humans; a1 and a2 contributed in the ledger, m is a plain member."""
    a1 = make_user("Ada Lovelace", orcid="0000-0002-1825-0097")
    a2 = make_user("Alan Turing")
    m = make_user("Mere Member")
    g = groups.create_group(db, "Paper group", a1.id, [a2.id, m.id], ai_policy="read")
    db.commit()
    from agora.modules.ledger import api as ledger

    ledger.log_contribution(db, g.id, "paper-1", a1.id, "idea", "had the idea")
    ledger.log_contribution(db, g.id, "paper-1", a1.id, "writing", "wrote it")
    ledger.log_contribution(db, g.id, "paper-1", a2.id, "code", "wrote code")
    db.commit()
    return type("W", (), {"a1": a1, "a2": a2, "m": m, "g": g})


@pytest.fixture
def posted(client, db, world):
    """A manuscript posted to the (fake) Zenodo with both authors confirmed."""
    from tests.conftest import auth

    h1, h2 = auth(world.a1), auth(world.a2)
    r = client.post("/v1/publishing/manuscripts", headers=h1, json={
        "group_id": world.g.id, "title": "A study", "abstract": "We study things.", "content": "# A study\nbody",
        "keywords": ["things"], "ledger_subject_id": "paper-1"})
    assert r.status_code == 201, r.text
    mid = r.json()["id"]
    assert client.post(f"/v1/publishing/manuscripts/{mid}/authors/sync", headers=h1, json={}).status_code == 200
    assert client.post(f"/v1/publishing/manuscripts/{mid}/ready", headers=h1).status_code == 200
    client.post(f"/v1/publishing/manuscripts/{mid}/authors/confirm", headers=h1, json={"orcid_consent": True})
    client.post(f"/v1/publishing/manuscripts/{mid}/authors/confirm", headers=h2, json={})
    r = client.post(f"/v1/publishing/manuscripts/{mid}/preprint", headers=h1, json={"target": "zenodo"})
    assert r.status_code == 201, r.text
    world.mid = mid
    world.deposit = r.json()
    return world
