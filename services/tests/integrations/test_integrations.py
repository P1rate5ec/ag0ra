from datetime import UTC

import httpx
import pytest

from agora.core import events
from agora.modules.integrations import api, service
from agora.modules.integrations import clients_more as cm
from agora.modules.integrations.clients import (
    ArxivClient,
    CrossrefClient,
    OpenAlexClient,
    OrcidClient,
    arxiv_search_expr,
)
from tests.conftest import auth


@pytest.fixture(autouse=True)
def _reset():
    cm.reset_clients()
    yield
    cm.reset_clients()


def W(i, doi=None, **kw):
    return {"external_id": i, "doi": doi, "title": f"Paper {i}", "year": 2021, "topics": [{"name": "t", "field": "f"}], **kw}


def mock(handler):
    return httpx.MockTransport(handler)


def test_consent_sync_list_delete(client, make_user, db):
    u = make_user(orcid="0000-0001-2345-6789")
    other = make_user()
    cm.set_client("orcid", cm.FakeClient({"0000-0001-2345-6789": [W("a", "10.1/X"), W("b")]}))
    h = auth(u)
    assert client.post("/v1/integrations/orcid/sync", headers=h).status_code == 409  # no consent yet
    assert client.post("/v1/integrations/orcid/connect", json={}, headers=h).status_code == 400
    r = client.post("/v1/integrations/orcid/connect", json={"consent": True}, headers=h)
    assert r.status_code == 200 and r.json()["account_id"] == "0000-0001-2345-6789"
    assert client.post("/v1/integrations/orcid/sync", headers=h).json()["count"] == 2
    assert client.post("/v1/integrations/orcid/sync", headers=h).json()["count"] == 2  # idempotent upsert
    works = client.get("/v1/integrations/works", headers=h).json()
    assert len(works) == 2 and {w["doi"] for w in works} == {"10.1/x", None}
    assert client.get("/v1/integrations/works", headers=auth(other)).json() == []
    assert client.delete("/v1/integrations/orcid", headers=h).json()["deleted_works"] == 2
    assert client.get("/v1/integrations/works", headers=h).json() == []
    assert client.get("/v1/integrations", headers=h).json()["connections"] == []
    assert client.post("/v1/integrations/nope/connect", json={"consent": True}, headers=h).status_code == 404


def test_synced_event_and_agent_blocked(client, make_user, db):
    u = make_user()
    bot = make_user(is_agent=True)
    cm.set_client("github", cm.FakeClient({"*": [W("1")]}))
    seen = []
    events.subscribe("integrations.synced")(lambda d, p: seen.append(p))
    h = auth(u)
    client.post("/v1/integrations/github/connect", json={"consent": True, "account_id": "octo"}, headers=h)
    client.post("/v1/integrations/github/sync", headers=h)
    assert seen and seen[-1]["count"] == 1 and seen[-1]["source"] == "github" and seen[-1]["user_id"] == u.id
    assert client.post("/v1/integrations/github/connect", json={"consent": True, "account_id": "x"}, headers=auth(bot)).status_code == 403


def test_google_scholar_link_only(client, make_user):
    h = auth(make_user())
    assert client.post("/v1/integrations/google_scholar/connect", json={"consent": True, "account_id": "https://evil.com/"}, headers=h).status_code == 422
    url = "https://scholar.google.com/citations?user=abc"
    assert client.post("/v1/integrations/google_scholar/connect", json={"consent": True, "account_id": url}, headers=h).status_code == 200
    assert client.post("/v1/integrations/google_scholar/sync", headers=h).json()["count"] == 0


def test_sync_failure_is_502(client, make_user):
    class Boom(cm.FakeClient):
        def fetch_works(self, account_id, **o):
            raise httpx.ConnectError("x")

    cm.set_client("openalex", Boom())
    h = auth(make_user())
    client.post("/v1/integrations/openalex/connect", json={"consent": True, "account_id": "A123"}, headers=h)
    assert client.post("/v1/integrations/openalex/sync", headers=h).status_code == 502


def test_api_functions(db, make_user):
    me = "0000-0001-2345-6789"
    a, b, c = make_user(orcid=me), make_user(orcid=me), make_user()
    cm.set_client("openalex", cm.FakeClient({"*": [W("W1", "10.5/abc", abstract="long abstract here", coauthor_keys=["A9", "A8"], references=["W77"])]}))
    cm.set_client("orcid", cm.FakeClient({"*": [W("o1", "10.5/ABC", coauthor_keys=["0000-1"])]}))
    for u in (a, b):
        for s in ("openalex", "orcid"):
            service.connect(db, u.id, s, True, me)
            service.sync(db, u.id, s)
    cm.set_client("openalex", cm.FakeClient({"*": [W("W2", "10.9/zzz", references=["W1"])]}))
    service.connect(db, c.id, "openalex", True, "A123")
    service.sync(db, c.id, "openalex")
    ws = api.works_for(db, a.id)
    assert len(ws) == 1 and ws[0]["abstract"] == "long abstract here" and ws[0]["coauthor_keys"] == ["0000-1", "A8", "A9"]
    assert api.coauthor_keys(db, a.id) == {"A9", "A8", "0000-1"}
    assert api.cited_by_users(db, "https://doi.org/10.5/ABC") == sorted([a.id, b.id, c.id])
    assert api.cited_by_users(db, "10.1/none") == []
    exp = api.export_user_data(db, a.id)
    assert len(exp["works"]) == 2 and len(exp["connections"]) == 2


def test_user_deleted_handler(db, make_user):
    a = make_user()
    cm.set_client("orcid", cm.FakeClient({"*": [W("o1")]}))
    service.connect(db, a.id, "orcid", True, "0000-0002-1825-0097")
    service.sync(db, a.id, "orcid")
    events.publish(db, "user.deleted", {"user_id": a.id})
    assert api.works_for(db, a.id) == [] and api.export_user_data(db, a.id)["connections"] == []


def test_resolve_paper(monkeypatch):
    p = {"title": "T", "abstract": "", "authors": ["A B"], "year": 2020, "doi": "10.1/x", "arxiv_id": None, "url": "u"}
    cm.set_client("crossref", cm.FakeClient(papers={"10.1/x": p}))
    cm.set_client("openalex", cm.FakeClient(papers={"10.1/x": {**p, "abstract": "filled"}}))
    cm.set_client("arxiv", cm.FakeClient(papers={"2101.00001": {**p, "doi": None, "arxiv_id": "2101.00001"}}))
    r = api.resolve_paper("https://doi.org/10.1/X")
    assert r["title"] == "T" and r["abstract"] == "filled" and r["doi"] == "10.1/x"
    assert api.resolve_paper("arXiv:2101.00001v2")["arxiv_id"] == "2101.00001"
    assert api.resolve_paper("https://arxiv.org/abs/2101.00001")["title"] == "T"
    assert api.resolve_paper("hello") is None and api.resolve_paper("10.99/none") is None


def test_new_arxiv_papers_fake():
    cm.set_client("arxiv", cm.FakeClient(new=[{"title": "N"}]))
    assert api.new_arxiv_papers("cs.LG") == [{"title": "N"}]


ATOM = """<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom"><entry>
<id>http://arxiv.org/abs/2101.00001v1</id><published>2026-12-01T10:00:00Z</published><title>Deep
 Things</title><summary> An abstract. </summary><author><name>Ann</name></author><author><name>Bo</name></author>
<category term="cs.LG"/></entry><entry><id>http://arxiv.org/abs/2001.00002v2</id><published>2020-01-01T00:00:00Z</published>
<title>Old</title><summary>x</summary><author><name>C</name></author></entry></feed>"""


def test_arxiv_client_parse_and_since():
    seen = {}

    def h(req):
        seen["q"] = dict(req.url.params)
        return httpx.Response(200, text=ATOM)

    c = ArxivClient(transport=mock(h))
    from datetime import datetime

    res = c.search_new("cs.LG stat.ML", datetime(2026, 11, 1, tzinfo=UTC))
    assert [r["arxiv_id"] for r in res] == ["2101.00001"]
    assert res[0]["title"] == "Deep Things" and res[0]["authors"] == ["Ann", "Bo"] and res[0]["year"] == 2026
    assert seen["q"]["search_query"] == "cat:cs.LG OR cat:stat.ML"
    assert arxiv_search_expr("protein folding") == 'all:"protein folding"'
    assert c.lookup_arxiv("2101.00001")["arxiv_id"] == "2101.00001"


def test_openalex_client():
    page = {"meta": {"next_cursor": None}, "results": [{
        "id": "https://openalex.org/W1", "doi": "https://doi.org/10.1/ABC", "title": "T", "publication_year": 2022,
        "abstract_inverted_index": {"Hello": [0], "world": [1]}, "cited_by_count": 7,
        "topics": [{"display_name": "Graphs", "field": {"display_name": "Mathematics"}}],
        "authorships": [{"author": {"id": "https://openalex.org/A5", "orcid": None}},
                        {"author": {"id": "https://openalex.org/A6", "orcid": "https://orcid.org/0000-0002"}}],
        "referenced_works": ["https://openalex.org/W9"]}]}
    seen = {}

    def h(req):
        seen["f"] = req.url.params["filter"]
        return httpx.Response(200, json=page)

    w = OpenAlexClient(transport=mock(h)).fetch_works("0000-0001-2345-6789")[0]
    assert seen["f"] == "author.orcid:https://orcid.org/0000-0001-2345-6789"
    assert w["abstract"] == "Hello world" and w["doi"] == "10.1/abc" and w["coauthor_keys"] == ["A5", "0000-0002"]
    assert w["topics"] == [{"name": "Graphs", "field": "Mathematics"}] and w["references"] == ["W9"] and w["external_id"] == "W1"


def test_orcid_and_crossref_clients():
    orcid = {"group": [{"work-summary": [{"put-code": 5, "title": {"title": {"value": "My paper"}},
             "external-ids": {"external-id": [{"external-id-type": "doi", "external-id-value": "10.1/Q"}]},
             "publication-date": {"year": {"value": "2019"}}, "url": None}]}]}
    w = OrcidClient(transport=mock(lambda r: httpx.Response(200, json=orcid))).fetch_works("0000-0002-1825-0097")[0]
    assert (w["title"], w["doi"], w["year"], w["external_id"]) == ("My paper", "10.1/q", 2019, "orcid:5")
    cr = {"message": {"DOI": "10.1/Q", "title": ["X"], "abstract": "<jats:p>Hi there</jats:p>", "URL": "u",
          "issued": {"date-parts": [[2018, 3]]}, "author": [{"given": "A", "family": "B"}]}}
    p = CrossrefClient(transport=mock(lambda r: httpx.Response(200, json=cr))).lookup_doi("10.1/q")
    assert p["abstract"] == "Hi there" and p["authors"] == ["A B"] and p["year"] == 2018
    assert CrossrefClient(transport=mock(lambda r: httpx.Response(404))).lookup_doi("10.1/q") is None
