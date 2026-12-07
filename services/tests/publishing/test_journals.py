import pytest

from agora.modules.publishing import clients
from tests.conftest import auth


@pytest.fixture
def journal_env(monkeypatch):
    monkeypatch.setenv("AGORA_FLAG_JOURNALS", "1")


@pytest.fixture
def reviewed(client, db, posted, make_user):
    rev = make_user("Rev")
    h, hr = auth(posted.a1), auth(rev)
    inv = client.post(f"/v1/publishing/manuscripts/{posted.mid}/invitations", headers=h, json={"reviewer_id": rev.id}).json()
    client.post(f"/v1/publishing/invitations/{inv['id']}/respond", headers=hr, json={"accept": True})
    client.post(f"/v1/publishing/invitations/{inv['id']}/review", headers=hr, json={"recommendation": "accept", "summary": "ok"})
    client.post(f"/v1/publishing/manuscripts/{posted.mid}/close-round", headers=h)
    return posted


def test_flag_off_by_default(client, make_user):
    admin = make_user("Admin")
    r = client.post("/v1/publishing/journals", headers=auth(admin, "admin"), json={"name": "J", "field": "x"})
    assert r.status_code == 404 and r.json()["detail"] == "feature not enabled"


def test_journal_lifecycle_with_recusal(client, db, reviewed, make_user, journal_env, _fake_clients, monkeypatch):
    adm = auth(make_user("Admin"), "admin")
    ed1, ed2, ed3, conflicted = (make_user(f"Ed{i}") for i in range(4))
    j = client.post("/v1/publishing/journals", headers=adm, json={"name": "Agora Open Physics", "field": "physics"}).json()
    assert j["issn_is_placeholder"] and j["status"] == "setup"
    assert any("policies" in p for p in j["activation_problems"])
    for u, role in ((ed1, "editor_in_chief"), (ed2, "handling_editor"), (ed3, "board_member"), (conflicted, "board_member")):
        assert client.post(f"/v1/publishing/journals/{j['id']}/board", headers=adm, json={"user_id": u.id, "role": role}).status_code == 201
    # not active until policies are real and an ISSN is assigned
    assert client.post(f"/v1/publishing/journals/{j['id']}/activate", headers=adm, json={}).status_code == 409
    from agora.modules.publishing import journals as jm
    from agora.modules.publishing.models import PubJournal

    row = db.get(PubJournal, j["id"])
    row.policies = {k: "Written policy" for k in jm.POLICY_KEYS}
    db.commit()
    assert client.post(f"/v1/publishing/journals/{j['id']}/activate", headers=adm, json={"issn": "1234-5679"}).status_code == 200

    # conflicted editor (connected to an author) must recuse
    from agora.modules.requests import api as reqs

    monkeypatch.setattr(reqs, "connections_of", lambda db, u: [conflicted.id] if u == reviewed.a1.id else [])
    r = client.post(f"/v1/publishing/journals/{j['id']}/submissions", headers=auth(conflicted), json={"manuscript_id": reviewed.mid})
    assert r.status_code == 403 and "recuse" in r.json()["detail"]
    # non-board member cannot select
    assert client.post(f"/v1/publishing/journals/{j['id']}/submissions", headers=auth(reviewed.m), json={"manuscript_id": reviewed.mid}).status_code == 403

    sub = client.post(f"/v1/publishing/journals/{j['id']}/submissions", headers=auth(ed2), json={"manuscript_id": reviewed.mid}).json()
    assert sub["integrity"]["scope"] == "local" and sub["integrity"]["similarity"]["status"] == "ok"
    assert sub["integrity"]["external"]["similarity"]["status"] == "not_configured"
    d = f"/v1/publishing/journals/{j['id']}/submissions/{sub['id']}"
    assert client.post(f"{d}/decision", headers=auth(ed2), json={"decision": "accept", "reasoning": "short"}).status_code == 400
    assert client.post(f"{d}/decision", headers=auth(conflicted), json={"decision": "accept", "reasoning": "x" * 30}).status_code == 403
    r = client.post(f"{d}/decision", headers=auth(ed2), json={"decision": "accept", "reasoning": "Sound methods and clear reviews."})
    assert r.status_code == 201 and r.json()["decisions"][0]["reasoning"].startswith("Sound")
    assert client.get(f"/v1/publishing/manuscripts/{reviewed.mid}", headers=auth(reviewed.a1)).json()["status"] == "accepted"
    # publishing needs author consent and the editor in chief
    assert client.post(f"{d}/publish", headers=auth(ed2)).status_code == 403
    assert client.post(f"{d}/publish", headers=auth(ed1)).status_code == 409
    client.post(f"{d}/consent", headers=auth(reviewed.a1))
    client.post(f"{d}/consent", headers=auth(reviewed.a2))
    assert client.post(f"{d}/consent", headers=auth(ed1)).status_code == 403
    out = client.post(f"{d}/publish", headers=auth(ed1)).json()
    assert out["status"] == "published" and out["doi"].startswith("10.5555/agora.article")
    assert _fake_clients.doi.registered[-1]["metadata"]["journal"]["issn"] == "1234-5679"
    from agora.core.models import EventLog

    assert any(e.type == "publishing.article_published" for e in db.query(EventLog).all())
    from agora.modules.publishing.models import PubCoiLog

    assert any(c.role == "editor" and c.user_id == conflicted.id for c in db.query(PubCoiLog).all())


def test_cannot_select_unreviewed(client, posted, make_user, journal_env, db):
    from agora.modules.publishing import journals as jm

    adm = make_user("Admin")
    j = jm.create_journal(db, adm.id, "J", "x")
    ed = make_user("Ed")
    jm.add_board_member(db, j, ed.id, "editor_in_chief")
    db.commit()
    r = client.post(f"/v1/publishing/journals/{j.id}/submissions", headers=auth(ed), json={"manuscript_id": posted.mid})
    assert r.status_code == 409


def test_crossref_doi_client_posts_xml_to_test_endpoint():
    import httpx

    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"] = str(req.url)
        seen["body"] = req.content
        return httpx.Response(200)

    c = clients.CrossrefDoi("10.5555", "l", "p", {"name": "Agora", "email": "e@x.org"}, transport=httpx.MockTransport(handler))
    res = c.register("article", {"title": "T", "url": "u", "date": "2026-12-05", "journal": {"name": "J", "issn": "1234-5679"},
                                 "authors": [{"name": "Ada Lovelace"}]})
    assert "test.crossref.org" in seen["url"] and b"journal_article" in seen["body"] and res["doi"].startswith("10.5555/")
