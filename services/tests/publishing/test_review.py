import pytest

from agora.core import groups
from agora.modules.publishing import clients
from tests.conftest import auth


@pytest.fixture
def people(make_user):
    return [make_user(f"Rev {i}") for i in range(6)]


def _patch_matching(monkeypatch, ids):
    from agora.modules.matching import api as matching

    monkeypatch.setattr(matching, "search_people", lambda db, text, exclude_user_ids=(), limit=20: [
        {"user_id": i, "score": 1.0 - n / 10, "why": "topic"} for n, i in enumerate(ids) if i not in exclude_user_ids])
    monkeypatch.setattr(matching, "fields_of", lambda db, uid: {"physics"} if uid in ids[:1] else {"biology"})


def test_coi_excludes_authors_group_connections_coauthors(client, db, posted, people, monkeypatch):
    from agora.modules.integrations import api as integ
    from agora.modules.requests import api as reqs

    r_ok, r_conn, r_co, r_group = people[0], people[1], people[2], people[3]
    groups.add_member(db, posted.g.id, r_group.id)
    db.commit()
    monkeypatch.setattr(reqs, "connections_of", lambda db, u: [r_conn.id] if u == posted.a1.id else [])
    monkeypatch.setattr(integ, "coauthor_keys", lambda db, u: {"openalex:A1"} if u in (r_co.id, posted.a2.id) else set())
    _patch_matching(monkeypatch, [r_ok.id, r_conn.id, r_co.id, r_group.id, posted.a1.id])
    h = auth(posted.a1)
    res = client.get(f"/v1/publishing/manuscripts/{posted.mid}/reviewers/suggest", headers=h).json()
    assert [c["user_id"] for c in res["candidates"]] == [r_ok.id]
    reasons = {e["user_id"]: e["reason"] for e in res["excluded"]}
    assert reasons[r_conn.id] == "connected to an author"
    assert reasons[r_co.id] == "shares co-authors with an author"
    assert reasons[r_group.id] == "member of the authors' group"
    assert res["candidates"][0]["other_field"] is True
    # direct invitation of a conflicted person is refused and the reason is logged
    r = client.post(f"/v1/publishing/manuscripts/{posted.mid}/invitations", headers=h, json={"reviewer_id": r_conn.id})
    assert r.status_code == 409 and "connected" in r.json()["detail"]
    from agora.modules.publishing.models import PubCoiLog

    db.expire_all()
    assert any(c.user_id == r_conn.id and c.reason == "connected to an author" and c.role == "reviewer"
               for c in db.query(PubCoiLog).all())
    r = client.post(f"/v1/publishing/manuscripts/{posted.mid}/invitations", headers=h, json={"reviewer_id": posted.a2.id})
    assert r.status_code == 409


def test_other_field_flag(client, posted, people, monkeypatch):
    _patch_matching(monkeypatch, [people[0].id, people[1].id])
    # people[1] is in "biology" while authors are mapped to biology too by default; make authors physics
    from agora.modules.matching import api as matching

    monkeypatch.setattr(matching, "fields_of", lambda db, uid: {"physics"} if uid in (posted.a1.id, posted.a2.id) else {"biology"})
    res = client.get(f"/v1/publishing/manuscripts/{posted.mid}/reviewers/suggest", headers=auth(posted.a1)).json()
    assert all(c["other_field"] for c in res["candidates"])


def test_full_review_flow_signed_with_doi_orcid_and_badge(client, db, posted, people, _fake_clients):
    rev = people[0]
    rev.orcid = "0000-0001-5109-3700"
    db.commit()
    h, hr = auth(posted.a1), auth(rev)
    inv = client.post(f"/v1/publishing/manuscripts/{posted.mid}/invitations", headers=h, json={"reviewer_id": rev.id}).json()
    assert client.get(f"/v1/publishing/manuscripts/{posted.mid}", headers=h).json()["status"] == "under_review"
    # invitation: only the reviewer can answer
    assert client.post(f"/v1/publishing/invitations/{inv['id']}/respond", headers=h, json={"accept": True}).status_code == 404
    # cannot review before accepting
    body = {"recommendation": "minor", "summary": "Good work", "weaknesses": "stats", "signed": True, "orcid_credit": True}
    assert client.post(f"/v1/publishing/invitations/{inv['id']}/review", headers=hr, json=body).status_code == 409
    assert client.post(f"/v1/publishing/invitations/{inv['id']}/respond", headers=hr, json={"accept": True}).status_code == 200
    cp = client.get(f"/v1/publishing/invitations/{inv['id']}/manuscript", headers=hr).json()
    assert cp["content"].startswith("# A study")
    r = client.post(f"/v1/publishing/invitations/{inv['id']}/review", headers=hr, json=body)
    assert r.status_code == 201 and r.json()["doi"].startswith("10.5555/")
    assert _fake_clients.orcid.reviews[0][0] == "0000-0001-5109-3700"
    shown = client.get(f"/v1/publishing/manuscripts/{posted.mid}/reviews", headers=h).json()[0]
    assert shown["reviewer_id"] == rev.id and shown["seal_id"]
    # author response, close round, revision, round 2 invitation
    assert client.post(f"/v1/publishing/reviews/{shown['id']}/responses", headers=h, json={"text": "Thanks"}).status_code == 201
    assert client.post(f"/v1/publishing/reviews/{shown['id']}/responses", headers=auth(rev), json={"text": "x"}).status_code == 404
    assert client.post(f"/v1/publishing/manuscripts/{posted.mid}/close-round", headers=h).json()["status"] == "reviewed"
    m = client.post(f"/v1/publishing/manuscripts/{posted.mid}/revision", headers=h, json={"content": "# v2"}).json()
    assert m["round"] == 2 and m["status"] == "under_review" and len(m["versions"]) == 2
    mine = client.get("/v1/publishing/invitations/mine", headers=hr).json()
    assert {i["round"] for i in mine} == {1, 2}
    # badges: peer reviewed with sealed evidence
    badges = client.get(f"/v1/publishing/manuscripts/{posted.mid}/badges", headers=h).json()
    pr = next(b for b in badges if b["kind"] == "peer_reviewed")
    assert pr["seal_id"] and pr["evidence"]["reviews"][0]["review_id"] == shown["id"]


def test_anonymous_reviewer_never_exposed_to_authors(client, db, posted, people, monkeypatch):
    rev = people[0]
    h, hr = auth(posted.a1), auth(rev)
    inv = client.post(f"/v1/publishing/manuscripts/{posted.mid}/invitations", headers=h, json={"reviewer_id": rev.id}).json()
    client.post(f"/v1/publishing/invitations/{inv['id']}/respond", headers=hr, json={"accept": True, "anonymous": True})
    r = client.post(f"/v1/publishing/invitations/{inv['id']}/review", headers=hr,
                    json={"recommendation": "major", "summary": "hmm", "signed": True})
    assert r.status_code == 201 and r.json()["signed"] is False  # anonymity once chosen cannot be undone
    from agora.core.models import EventLog
    from agora.modules.notifications import api as _n  # noqa: F401  (module present)

    for who in (posted.a1, posted.a2, posted.m):
        hh = auth(who)
        for url in (f"/v1/publishing/manuscripts/{posted.mid}/reviews", f"/v1/publishing/manuscripts/{posted.mid}/invitations",
                    f"/v1/publishing/manuscripts/{posted.mid}", f"/v1/publishing/manuscripts/{posted.mid}/badges"):
            resp = client.get(url, headers=hh)
            assert resp.status_code == 200, url
            assert rev.id not in resp.text, url
            assert "Rev 0" not in resp.text, url
        # notifications and events carry no reviewer id either
    for e in db.query(EventLog).all():
        if e.type in ("publishing.review_submitted",):
            assert rev.id not in str(e.payload)
    notes = client.get("/v1/notifications", headers=auth(posted.a1))
    if notes.status_code == 200:
        assert rev.id not in notes.text
    # the reviewer still sees their own review with their id
    own = client.get(f"/v1/publishing/manuscripts/{posted.mid}/reviews", headers=hr).json()[0]
    assert own["reviewer_id"] == rev.id and own["mine"] is True
    # peer-reviewed badge evidence does not name the reviewer
    assert rev.id not in client.get(f"/v1/publishing/manuscripts/{posted.mid}/badges", headers=h).text
    # export for author does not contain it either
    from agora.modules.publishing import api

    assert rev.id not in str(api.export_user_data(db, posted.a1.id))


def test_reviewer_access_limited_and_reminders(client, db, posted, people):
    from datetime import timedelta

    from agora.core.ids import utcnow
    from agora.modules.publishing import review

    rev, other = people[0], people[1]
    h = auth(posted.a1)
    inv = client.post(f"/v1/publishing/manuscripts/{posted.mid}/invitations", headers=h,
                      json={"reviewer_id": rev.id, "due_days": 2}).json()
    # a stranger sees nothing; an invitee who has not accepted cannot read the manuscript text
    assert client.get(f"/v1/publishing/manuscripts/{posted.mid}/reviews", headers=auth(other)).status_code == 404
    assert client.get(f"/v1/publishing/invitations/{inv['id']}/manuscript", headers=auth(rev)).status_code == 404
    assert review.send_reminders(db) == 1
    assert review.send_reminders(db, utcnow() + timedelta(days=5)) == 1
    assert review.send_reminders(db, utcnow() + timedelta(days=6)) == 1
    assert review.send_reminders(db, utcnow() + timedelta(days=7)) == 0  # capped at 3
    db.commit()  # release the invitation row locks before the app's own session updates it (Postgres)
    client.post(f"/v1/publishing/invitations/{inv['id']}/respond", headers=auth(rev), json={"accept": False})
    assert client.post(f"/v1/publishing/invitations/{inv['id']}/respond", headers=auth(rev), json={"accept": True}).status_code == 409


def test_open_badges_need_registry_evidence(client, db, posted):
    from agora.modules.ipregistry import api as ip

    h = auth(posted.a1)
    sha = "a" * 64
    rec = ip.register(db, posted.a1.id, "dataset", "Data", sha, "CC-BY-4.0", None, {"visibility": "public"})
    db.commit()
    url = f"/v1/publishing/manuscripts/{posted.mid}/badges/open"
    assert client.post(url, headers=h, json={"kind": "open_data", "url": "https://d"}).status_code == 400
    assert client.post(url, headers=h, json={"kind": "open_code", "url": "https://d", "ip_record_id": rec["id"]}).status_code == 400
    r = client.post(url, headers=h, json={"kind": "open_data", "url": "https://d", "ip_record_id": rec["id"]})
    assert r.status_code == 201 and r.json()["evidence"]["sha256"] == sha and r.json()["seal_id"]


def test_replicated_badge_from_missingpiece(client, db, posted, monkeypatch):
    from agora.modules.missingpiece import api as mp

    monkeypatch.setattr(mp, "badges_for", lambda db, kind, sid: ["reproducible"] if sid == posted.mid else [])
    badges = client.get(f"/v1/publishing/manuscripts/{posted.mid}/badges", headers=auth(posted.a1)).json()
    assert [b["kind"] for b in badges] == ["replicated"]


def test_status_api_and_default_clients_are_fakes():
    clients.set_clients()
    assert isinstance(clients.get_zenodo(), clients.FakeZenodo)
    assert isinstance(clients.get_doi(), clients.FakeDoi)
