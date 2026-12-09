"""Onboarding's optional works import: only the ORCID iD from the member's ORCID sign-in is used, so the works are
tied to an identity ORCID verified (fake clients, no network)."""
import pytest

from agora.modules.integrations import api, service
from agora.modules.integrations import clients_more as cm
from tests.conftest import auth

ORCID = "0000-0001-2345-6789"
OTHER = "0000-0002-1111-1115"  # valid check digit (connect validates strictly)


@pytest.fixture(autouse=True)
def _reset():
    cm.reset_clients()
    yield
    cm.reset_clients()


def W(i, doi=None):
    return {"external_id": i, "doi": doi, "title": f"Paper {i}", "year": 2021, "topics": [{"name": "t", "field": "f"}]}


def _fakes():
    cm.set_client("orcid", cm.FakeClient({ORCID: [W("a", "10.1/a")], OTHER: [W("stolen")]}))
    cm.set_client("openalex", cm.FakeClient({ORCID: [W("b", "10.1/b")], OTHER: [W("stolen2")]}))


def test_available_only_with_orcid_sign_in(client, make_user):
    assert client.get("/v1/integrations/verified", headers=auth(make_user(orcid=ORCID))).json() == {
        "available": True, "orcid": ORCID, "sources": ["orcid", "openalex"]}
    assert client.get("/v1/integrations/verified", headers=auth(make_user())).json()["available"] is False


def test_import_uses_signed_in_orcid_and_marks_verified(client, make_user):
    _fakes()
    h = auth(make_user(orcid=ORCID))
    r = client.post("/v1/integrations/verified-import", headers=h, json={"sources": ["orcid", "openalex"]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["orcid"] == ORCID and body["imported"] == {"orcid": 1, "openalex": 1} and body["errors"] == {}
    assert {w["title"] for w in body["works"]} == {"Paper a", "Paper b"} and all(w["verified"] for w in body["works"])
    works = client.get("/v1/integrations/works", headers=h).json()
    assert {w["title"] for w in works} == {"Paper a", "Paper b"} and all(w["verified"] for w in works)
    conns = client.get("/v1/integrations", headers=h).json()["connections"]
    assert {c["source"] for c in conns} == {"orcid", "openalex"} and all(c["verified"] for c in conns)


def test_no_orcid_sign_in_is_refused_and_nothing_connected(client, make_user):
    _fakes()
    h = auth(make_user())
    r = client.post("/v1/integrations/verified-import", headers=h, json={"sources": ["orcid"]})
    assert r.status_code == 409
    assert client.get("/v1/integrations", headers=h).json()["connections"] == []


def test_typed_orcid_stays_unverified(client, make_user):
    """Connecting by hand with someone else's iD still works (no feature removed) but is never marked verified,
    and the verified import overwrites it with the signed-in iD."""
    _fakes()
    h = auth(make_user(orcid=ORCID))
    client.post("/v1/integrations/orcid/connect", headers=h, json={"consent": True, "account_id": OTHER})
    client.post("/v1/integrations/orcid/sync", headers=h)
    works = client.get("/v1/integrations/works", headers=h).json()
    assert [w["title"] for w in works] == ["Paper stolen"] and works[0]["verified"] is False
    client.post("/v1/integrations/verified-import", headers=h, json={"sources": ["orcid"]})
    conns = client.get("/v1/integrations", headers=h).json()["connections"]
    assert conns[0]["account_id"] == ORCID and conns[0]["verified"] is True
    works = client.get("/v1/integrations/works", headers=h).json()
    assert [w["title"] for w in works] == ["Paper a"] and works[0]["verified"] is True  # the typed iD's works are gone


def test_one_source_failing_keeps_the_other(client, make_user, db):
    class Down:
        def fetch_works(self, account, dois=()):
            raise ValueError("down")

    cm.set_client("orcid", cm.FakeClient({ORCID: [W("a")]}))
    cm.set_client("openalex", Down())
    u = make_user(orcid=ORCID)
    out = api.import_verified_works(db, u.id)
    assert out["imported"] == {"orcid": 1} and "openalex" in out["errors"]


def test_agents_cannot_import_and_bad_sources_rejected(client, make_user, db):
    assert client.post("/v1/integrations/verified-import", headers=auth(make_user(orcid=ORCID, is_agent=True)),
                       json={}).status_code == 403
    u = make_user(orcid=ORCID)
    with pytest.raises(service.IntegrationError) as e:
        api.import_verified_works(db, u.id, ("github",))
    assert e.value.status == 422
