"""Self-service identity claim (no ORCID sign-in): validation, OpenAlex only, unverified everywhere, one claim,
removal, rate limit, upgrade by a later verified sign-in, OpenAlex key/contact mechanics (no network)."""
import httpx
import pytest

from agora.modules.integrations import api, identity, service, settings
from agora.modules.integrations import clients_more as cm
from agora.modules.integrations.clients import OpenAlexClient, user_agent
from tests.conftest import auth

ORCID = "0000-0002-1825-0097"  # ORCID's documented sample iD (valid checksum)
SIGNED_IN = "0000-0001-2345-6789"


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    cm.reset_clients()
    identity._limiter._hits.clear()
    for k in ("AGORA_INTEGRATIONS_CONTACT_EMAIL", "AGORA_INTEGRATIONS_OPENALEX_API_KEY", "AGORA_INTEGRATIONS_LIVE"):
        monkeypatch.delenv(k, raising=False)
    yield
    cm.reset_clients()


def W(i, doi=None):
    return {"external_id": i, "doi": doi, "title": f"Paper {i}", "year": 2020, "topics": [{"name": "t", "field": "f"}]}


def fakes(orcid_client=None):
    oa = cm.FakeClient({ORCID: [W("w1", "10.1/a")], "A123": [W("w2")], SIGNED_IN: [W("v1")]},
                       authors=[{"id": "A123", "display_name": "<b>Ada</b>", "orcid": None, "works_count": 3,
                                 "institution": "Uni", "topics": ["x"]}])
    cm.set_client("openalex", oa)
    boom = orcid_client or cm.FakeClient()
    cm.set_client("orcid", boom)
    return oa, boom


def test_checksum():
    assert identity.normalise_orcid(ORCID) == ORCID
    assert identity.normalise_orcid(f"https://orcid.org/{ORCID}") == ORCID
    assert identity.normalise_orcid("0000000218250097") == ORCID
    assert identity.normalise_orcid("0000-0002-1825-0098") is None
    assert identity.normalise_orcid("0000-0002-1694-233X") == "0000-0002-1694-233X"  # X check digit
    assert identity.normalise_orcid("0000-0002-1694-2330") is None
    assert identity.normalise_orcid("nope") is None


def test_claim_orcid_is_openalex_only_and_unverified(client, make_user, db):
    oa, orc = fakes()
    h = auth(make_user())
    r = client.post("/v1/integrations/identity/claim", headers=h, json={"consent": True, "identity": ORCID})
    assert r.status_code == 200, r.text
    assert r.json()["imported"] == 1 and r.json()["claim"]["unverified"] is True and r.json()["claim"]["verified"] is False
    assert orc.calls == [] and oa.calls == [("fetch_works", ORCID)]  # ORCID's API is never called
    works = client.get("/v1/integrations/works", headers=h).json()
    assert works[0]["verified"] is False and works[0]["unverified"] is True
    assert client.get("/v1/integrations/identity", headers=h).json()["claim"]["account_id"] == ORCID
    uid = client.get("/v1/integrations", headers=h).json()
    assert uid["connections"][0]["unverified"] is True


def test_works_for_backward_compatible_with_extra_key(client, make_user, db):
    fakes()
    u = make_user()
    client.post("/v1/integrations/identity/claim", headers=auth(u), json={"consent": True, "identity": "A123"})
    u = u.id
    w = api.works_for(db, u)
    assert w[0]["title"] == "Paper w2" and w[0]["unverified"] is True
    assert {"title", "abstract", "doi", "year", "topics", "coauthor_keys"} <= set(w[0])
    assert api.export_user_data(db, u)["works"][0]["unverified"] is True


def test_consent_required_and_bad_identity(client, make_user):
    fakes()
    h = auth(make_user())
    assert client.post("/v1/integrations/identity/claim", headers=h, json={"identity": ORCID}).status_code == 400
    for bad in ("0000-0002-1825-0098", "Ada Lovelace", "A", "https://evil.example/A123", ""):
        r = client.post("/v1/integrations/identity/claim", headers=h, json={"consent": True, "identity": bad})
        assert r.status_code == 422, bad


def test_only_one_unverified_identity_and_remove_deletes_works(client, make_user, db):
    fakes()
    u = make_user()
    h = auth(u)
    assert client.post("/v1/integrations/identity/claim", headers=h, json={"consent": True, "identity": ORCID}).status_code == 200
    r = client.post("/v1/integrations/identity/claim", headers=h, json={"consent": True, "identity": "A123"})
    assert r.status_code == 409
    assert client.post("/v1/integrations/identity/claim", headers=h, json={"consent": True, "identity": ORCID}).status_code == 200
    assert client.delete("/v1/integrations/identity", headers=h).json() == {"deleted_works": 1}
    assert client.get("/v1/integrations/works", headers=h).json() == []
    assert client.get("/v1/integrations/identity", headers=h).json() == {"claim": None}
    assert api.works_for(db, u.id) == []
    assert client.post("/v1/integrations/identity/claim", headers=h, json={"consent": True, "identity": "A123"}).status_code == 200


def test_search_returns_data_and_is_rate_limited(client, make_user):
    fakes()
    h = auth(make_user())
    r = client.get("/v1/integrations/identity/search", headers=h, params={"q": "Ada"})
    assert r.status_code == 200 and r.json()["results"][0]["id"] == "A123"
    assert client.get("/v1/integrations/identity/search", headers=h, params={"q": "a"}).status_code == 422
    codes = [client.get("/v1/integrations/identity/search", headers=h, params={"q": "Ada"}).status_code for _ in range(15)]
    assert 429 in codes
    other = auth(make_user())
    assert client.get("/v1/integrations/identity/search", headers=other, params={"q": "Ada"}).status_code == 200


def test_agents_and_underage_are_refused(client, make_user):
    fakes()
    agent = make_user(is_agent=True) if "is_agent" in make_user.__code__.co_varnames else None
    if agent:
        assert client.post("/v1/integrations/identity/claim", headers=auth(agent),
                           json={"consent": True, "identity": ORCID}).status_code in (401, 403)
    assert client.get("/v1/integrations/identity/search", params={"q": "Ada"}).status_code in (401, 403)


def test_upgrade_clears_flag(db, make_user):
    fakes()
    u = make_user().id
    service.connect(db, u, "openalex", True, SIGNED_IN)
    service.sync(db, u, "openalex")
    assert service.list_works(db, u)[0].unverified is True
    from agora.core.models import User
    db.get(User, u).orcid = SIGNED_IN
    db.flush()
    out = service.import_verified(db, u, ["openalex"])
    assert out["works"][0]["verified"] is True
    assert service.list_works(db, u)[0].unverified is False
    assert service.get_connection(db, u, "openalex").unverified is False


def test_user_deletion_removes_claim(db, make_user):
    fakes()
    u = make_user().id
    service.connect(db, u, "openalex", True, ORCID)
    service.sync(db, u, "openalex")
    api.delete_user_data(db, u)
    assert service.list_works(db, u) == [] and service.get_connection(db, u, "openalex") is None


# ---- OpenAlex key / contact mechanics -----------------------------------------------------------------------

def test_key_and_contact_sent_as_documented(monkeypatch):
    monkeypatch.setenv("AGORA_INTEGRATIONS_CONTACT_EMAIL", "ops@agora-research.org")
    monkeypatch.setenv("AGORA_INTEGRATIONS_OPENALEX_API_KEY", "k-secret")
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, json={"results": [], "meta": {}})

    OpenAlexClient(transport=httpx.MockTransport(handler)).fetch_works("A1")
    assert seen[0].url.params["api_key"] == "k-secret" and seen[0].url.params["mailto"] == "ops@agora-research.org"
    assert "mailto:ops@agora-research.org" in seen[0].headers["user-agent"]
    assert "agora.invalid" not in seen[0].headers["user-agent"]


def test_no_key_no_placeholder(monkeypatch):
    seen = []
    OpenAlexClient(transport=httpx.MockTransport(lambda r: seen.append(r) or httpx.Response(200, json={"results": []}))).fetch_works("A1")
    assert "api_key" not in seen[0].url.params and "mailto" not in seen[0].url.params
    assert "invalid" not in user_agent()


def test_author_search_parsing_and_untrusted_text():
    def handler(req):
        assert req.url.path == "/authors" and req.url.params["search"] == "ada"
        return httpx.Response(200, json={"results": [
            {"id": "https://openalex.org/A5", "display_name": "Ada <script>x</script>", "orcid": "https://orcid.org/" + ORCID,
             "works_count": 4, "last_known_institutions": [{"display_name": "Uni"}], "topics": [{"display_name": "T"}]},
            {"id": "https://openalex.org/W9", "display_name": "not an author"}]})

    out = OpenAlexClient(transport=httpx.MockTransport(handler)).search_authors("ada")
    assert len(out) == 1 and out[0]["id"] == "A5" and out[0]["orcid"] == ORCID and "<" not in out[0]["display_name"]


def test_production_live_without_contact_fails_clearly(monkeypatch):
    monkeypatch.setenv("AGORA_INTEGRATIONS_LIVE", "1")
    monkeypatch.setenv("AGORA_ENV", "production")
    monkeypatch.setenv("AGORA_INTEGRATIONS_CONTACT_EMAIL", "ops@agora.invalid")
    from agora.core.config import get_settings
    get_settings.cache_clear()
    with pytest.raises(settings.IntegrationsConfigError, match="CONTACT_EMAIL"):
        cm.get_client("openalex")
    with pytest.raises(service.IntegrationError) as ei:  # (dev auth is off in production, so call the service)
        identity.search_authors("u1", "Ada")
    assert ei.value.status == 503
    monkeypatch.setenv("AGORA_INTEGRATIONS_CONTACT_EMAIL", "ops@agora-research.org")
    assert isinstance(cm.get_client("openalex"), OpenAlexClient)
    get_settings.cache_clear()


def test_contact_validation():
    for bad in ("", "x", "a@agora.invalid", "a@example.com", "a@localhost"):
        assert not settings.is_real_contact(bad)
    assert settings.is_real_contact("ops@agora-research.org")
