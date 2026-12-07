from agora.modules.publishing import api, crossref_xml
from tests.conftest import auth


def test_ledger_authors_credit_and_confirmation_gate(client, world, _fake_clients, social):
    h1, h2 = auth(world.a1), auth(world.a2)
    mid = client.post("/v1/publishing/manuscripts", headers=h1, json={
        "group_id": world.g.id, "title": "T", "abstract": "A", "content": "x", "ledger_subject_id": "paper-1"}).json()["id"]
    authors = client.post(f"/v1/publishing/manuscripts/{mid}/authors/sync", headers=h1, json={}).json()
    assert {a["user_id"] for a in authors} == {world.a1.id, world.a2.id}
    assert any("Software" in a["roles"] for a in authors)
    assert client.post(f"/v1/publishing/manuscripts/{mid}/ready", headers=h1).status_code == 200
    # deposit blocked until every author confirmed
    r = client.post(f"/v1/publishing/manuscripts/{mid}/preprint", headers=h1, json={})
    assert r.status_code == 403
    assert _fake_clients.zenodo.depositions == {}
    client.post(f"/v1/publishing/manuscripts/{mid}/authors/confirm", headers=h1, json={"orcid_consent": True})
    assert client.post(f"/v1/publishing/manuscripts/{mid}/preprint", headers=h1, json={}).status_code == 403
    # a non-author member cannot confirm
    assert client.post(f"/v1/publishing/manuscripts/{mid}/authors/confirm", headers=auth(world.m), json={}).status_code == 403
    client.post(f"/v1/publishing/manuscripts/{mid}/authors/confirm", headers=h2, json={})
    r = client.post(f"/v1/publishing/manuscripts/{mid}/preprint", headers=h1, json={})
    assert r.status_code == 201 and r.json()["doi"].startswith("10.5072/")
    from agora.core import db as core_db

    s = core_db.session_factory()()
    assert api.manuscript_status(s, mid)["status"] == "preprint_posted"
    s.close()


def test_preprint_seal_orcid_feed_event(client, db, posted, _fake_clients, social):
    from agora.core.models import EventLog
    from agora.modules.seal import api as seal_api

    m = client.get(f"/v1/publishing/manuscripts/{posted.mid}", headers=auth(posted.a1)).json()
    assert m["status"] == "preprint_posted" and m["doi"]
    v = m["versions"][0]
    assert len(v["sha256"]) == 64 and v["seal_id"]
    assert seal_api.verify_hash(db, v["seal_id"], v["sha256"])
    # only the consenting author with an ORCID iD gets the work pushed
    assert len(_fake_clients.orcid.works) == 1 and _fake_clients.orcid.works[0][0] == "0000-0002-1825-0097"
    assert social.statuses and posted.deposit["doi"] in social.statuses[-1]["text"]
    ev = [e for e in db.query(EventLog).all() if e.type == "publishing.preprint_posted"]
    assert ev and ev[0].payload == {"manuscript_id": posted.mid, "doi": posted.deposit["doi"], "group_id": posted.g.id}
    meta = next(iter(_fake_clients.zenodo.depositions.values()))["metadata"]
    assert meta["access_right"] == "open" and meta["creators"][0]["orcid"] == "0000-0002-1825-0097"


def test_arxiv_is_a_package_not_a_submission(client, world):
    h1 = auth(world.a1)
    mid = client.post("/v1/publishing/manuscripts", headers=h1, json={
        "group_id": world.g.id, "title": "T", "abstract": "A", "content": "x", "format": "latex"}).json()["id"]
    client.post(f"/v1/publishing/manuscripts/{mid}/authors/sync", headers=h1, json={"manual": [
        {"user_id": world.a1.id, "roles": ["Writing - original draft"]}]})
    client.post(f"/v1/publishing/manuscripts/{mid}/ready", headers=h1)
    client.post(f"/v1/publishing/manuscripts/{mid}/authors/confirm", headers=h1, json={})
    r = client.post(f"/v1/publishing/manuscripts/{mid}/preprint", headers=h1, json={"target": "arxiv"}).json()
    assert r["status"] == "package_prepared" and r["doi"] is None
    assert "the author submits" in r["package"]["checklist"][0]
    assert client.get(f"/v1/publishing/manuscripts/{mid}", headers=h1).json()["status"] == "ready"
    r2 = client.post(f"/v1/publishing/manuscripts/{mid}/deposits/{r['id']}/confirm", headers=h1, json={"identifier": "arXiv:2612.00001"})
    assert r2.status_code == 200
    assert client.get(f"/v1/publishing/manuscripts/{mid}", headers=h1).json()["status"] == "preprint_posted"


def test_access_control(client, world, make_user):
    outsider = make_user("Out")
    mid = client.post("/v1/publishing/manuscripts", headers=auth(world.a1), json={
        "group_id": world.g.id, "title": "T"}).json()["id"]
    assert client.get(f"/v1/publishing/manuscripts/{mid}", headers=auth(outsider)).status_code == 404
    assert client.post("/v1/publishing/manuscripts", headers=auth(outsider), json={"group_id": world.g.id, "title": "x"}).status_code == 403
    assert client.post(f"/v1/publishing/manuscripts/{mid}/versions", headers=auth(outsider), json={"content": "x"}).status_code == 404


def test_agent_cannot_confirm(client, world, make_user, db):
    from agora.core import groups

    bot = make_user("Bot", is_agent=True)
    groups.add_member(db, world.g.id, bot.id)
    db.commit()
    mid = client.post("/v1/publishing/manuscripts", headers=auth(world.a1), json={"group_id": world.g.id, "title": "T"}).json()["id"]
    assert client.post(f"/v1/publishing/manuscripts/{mid}/authors/confirm", headers=auth(bot), json={}).status_code == 403


def test_versions_hash_and_freeze(client, world):
    import hashlib

    h1 = auth(world.a1)
    mid = client.post("/v1/publishing/manuscripts", headers=h1, json={"group_id": world.g.id, "title": "T", "content": "v1"}).json()["id"]
    v2 = client.post(f"/v1/publishing/manuscripts/{mid}/versions", headers=h1, json={"content": "v2 text"}).json()
    assert v2["number"] == 2 and v2["sha256"] == hashlib.sha256(b"v2 text").hexdigest()


def test_crossref_xml_escapes_and_has_doi():
    xml = crossref_xml.build("preprint", "10.5555/x", {"title": "A <b>&</b> B", "url": "https://e/x", "date": "2026-12-05",
                                                       "authors": [{"name": "Ada Lovelace", "orcid": "0000-0002-1825-0097"}]},
                             {"name": "Agora", "email": "a@b.c"})
    import xml.etree.ElementTree as ET

    root = ET.fromstring(xml)
    assert "A <b>&</b> B" in "".join(root.itertext())
    assert "10.5555/x" in xml and "posted_content" in xml
    rev = crossref_xml.build("review", "10.5555/r", {"title": "R", "url": "https://e/r", "reviewed_doi": "10.5555/x",
                                                     "signed": False}, {"name": "Agora"})
    ET.fromstring(rev)
    assert "isReviewOf" in rev
    art = crossref_xml.build("article", "10.5555/a", {"title": "T", "url": "u", "journal": {"name": "J", "issn": "0000-0000"}}, {})
    ET.fromstring(art)


def test_real_adapters_use_injected_transport():
    import httpx

    from agora.modules.publishing.clients import CrossrefDoi, HttpZenodo

    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((req.method, str(req.url)))
        if req.url.path.endswith("/deposit/depositions") and req.method == "POST":
            return httpx.Response(201, json={"id": 7, "links": {"bucket": "https://sandbox.zenodo.org/api/files/b1"}})
        if req.url.path.endswith("actions/publish"):
            return httpx.Response(202, json={"id": 7, "doi": "10.5072/zenodo.7"})
        return httpx.Response(200, json={})

    z = HttpZenodo("tok", transport=httpx.MockTransport(handler))
    d = z.create_deposition()
    z.upload(d, "m.md", b"x")
    z.set_metadata(d, {"title": "t"})
    assert z.publish(d)["doi"] == "10.5072/zenodo.7"
    assert all("sandbox.zenodo.org" in u for _, u in seen)
    cr = CrossrefDoi("10.5555", "l", "p", {"name": "A", "email": "e"}, transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    res = cr.register("preprint", {"title": "t", "url": "u", "date": "2026-01-01"})
    assert res["doi"].startswith("10.5555/") and res["status"] == "submitted"


def test_preprint_milestone_survives_event_retention(db):
    """makingof reads publishing.preprint_posted from event_log: kept past the default 7 days, ids and DOI only."""
    from datetime import timedelta

    from agora.core import events
    from agora.core.ids import utcnow
    from agora.core.models import EventLog
    from agora.modules.publishing import manuscripts  # noqa: F401 - registers the persisted fields

    events.publish(db, "publishing.preprint_posted", {"manuscript_id": "m1", "doi": "10.5072/x", "group_id": "g1",
                                                      "title": "secret title"})
    events.publish(db, "publishing.review_submitted", {"manuscript_id": "m1", "review_id": "r1", "group_id": "g1"})
    db.flush()
    events.purge_expired(db, now=utcnow() + timedelta(days=30))
    rows = {e.type: e.payload for e in db.query(EventLog).all()}
    assert rows["publishing.preprint_posted"] == {"manuscript_id": "m1", "doi": "10.5072/x", "group_id": "g1"}
    assert "publishing.review_submitted" not in rows  # default retention
