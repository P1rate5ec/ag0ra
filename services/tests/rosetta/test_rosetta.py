import json

import pytest

from agora.modules.rosetta import api, search, service
from agora.modules.rosetta.models import RosettaFeedback
from tests.conftest import auth


def work(wid, field="Statistical physics", title="Percolation on random graphs", authors=None):
    return {"id": wid, "doi": f"10.1/{wid}", "title": title, "abstract": "threshold phenomena", "year": 2015,
            "field": field, "authors": authors or [{"name": "Ada Phys", "orcid": "https://orcid.org/0000-0001",
                                                    "openalex_id": "https://openalex.org/A1", "corresponding": True}]}


@pytest.fixture
def setup(db, make_user, fake_llm, monkeypatch):
    user = make_user("Epi")
    from agora.modules.profile import api as papi
    monkeypatch.setattr(papi, "get_profile", lambda db_, uid: {"fields": ["Epidemiology"], "open_questions": ["How do outbreaks spread?"], "bio": ""})
    monkeypatch.setattr(papi, "profile_text", lambda db_, uid: "epidemiology outbreak spread")
    from agora.modules.integrations import api as iapi
    monkeypatch.setattr(iapi, "works_for", lambda db_, uid: [])
    from agora.modules.matching import api as mapi
    monkeypatch.setattr(mapi, "search_people", lambda *a, **k: [])
    monkeypatch.setattr(mapi, "fields_of", lambda *a, **k: set())
    monkeypatch.setattr(service, "ai_opted_in", lambda db_, uid: True)
    fake = search.FakeSearch([work("W1"), work("W2", field="Epidemiology", title="Own field"), ])
    search.set_client(fake)
    yield user, fake
    search.set_client(None)


def script(fake_llm, picks):
    fake_llm.responses[:] = [
        json.dumps({"problems": [{"problem": "spread on contact networks", "method": "simulation"}]}),
        json.dumps({"queries": ["threshold of connectivity in random graphs"]}),
        json.dumps({"picks": picks}),
    ]


def test_report_keeps_only_real_papers_and_other_fields(db, setup, fake_llm):
    user, fake = setup
    script(fake_llm, [{"id": "W1", "your_term": "outbreak", "their_term": "percolation", "explanation": "What you call an outbreak, they call percolation. Same threshold."}])
    rep = api.blind_spot_report(db, user.id)
    assert len(rep["items"]) == 1
    item = rep["items"][0]
    assert item["paper"]["id"] == "W1" and item["paper"]["doi"] == "10.1/W1" and item["status"] == "suggested"
    assert item["person"]["kind"] == "author" and "@" not in json.dumps(item["person"])
    assert fake.calls[0][1] == ["epidemiology"]  # own fields passed to the search filter


def test_llm_invented_id_is_dropped(db, setup, fake_llm):
    user, _ = setup
    script(fake_llm, [{"id": "W999", "explanation": "invented"}, {"id": "W2", "explanation": "own field"}])
    assert api.blind_spot_report(db, user.id)["items"] == []


def test_fallback_without_valid_llm_json(db, setup, fake_llm):
    user, fake = setup
    fake_llm.responder = lambda s, m: "not json"
    assert api.blind_spot_report(db, user.id)["items"] == []
    assert fake.calls[0][0] == "How do outbreaks spread?"  # their own open question was searched


def test_member_preferred_as_person(db, setup, fake_llm, make_user, monkeypatch):
    user, _ = setup
    other = make_user("Physicist")
    from agora.modules.matching import api as mapi
    from agora.modules.profile import api as papi
    monkeypatch.setattr(mapi, "search_people", lambda *a, **k: [{"user_id": other.id, "score": 0.5, "why": ""}])
    monkeypatch.setattr(papi, "visible_profile", lambda db_, uid, v: {"display_name": "Physicist"})
    script(fake_llm, [{"id": "W1", "explanation": "x"}])
    assert api.blind_spot_report(db, user.id)["items"][0]["person"]["user_id"] == other.id


def test_routes_rate_limit_feedback_stale(client, db, setup, fake_llm, monkeypatch):
    user, _ = setup
    h = auth(user)
    script(fake_llm, [{"id": "W1", "explanation": "x"}])
    r = client.get("/v1/rosetta/report", headers=h)
    assert r.status_code == 200
    key = r.json()["items"][0]["key"]
    assert client.post("/v1/rosetta/feedback", json={"item_key": key, "verdict": "useful"}, headers=h).status_code == 200
    assert client.post("/v1/rosetta/feedback", json={"item_key": "nope", "verdict": "wrong"}, headers=h).status_code == 404
    assert client.post("/v1/rosetta/feedback", json={"item_key": key, "verdict": "bad"}, headers=h).status_code == 422
    from agora.core import events
    events.publish(db, "profile.updated", {"user_id": user.id})
    db.commit()
    assert client.get("/v1/rosetta/report", headers=h).json()["stale"] is True
    fake_llm.responder = lambda s, m: "{}"
    assert client.post("/v1/rosetta/report/regenerate", headers=h).status_code == 200
    row = service.get_row(db, user.id)
    db.refresh(row)
    row.runs = [service.utcnow().isoformat()] * 3
    db.commit()
    r = client.post("/v1/rosetta/report/regenerate", headers=h)
    assert r.status_code == 429 and "too often" in r.json()["detail"]
    assert client.get("/v1/rosetta/report").status_code == 401


def test_export_and_delete(db, setup, fake_llm):
    user, _ = setup
    script(fake_llm, [{"id": "W1", "explanation": "x"}])
    row = api.blind_spot_report(db, user.id)
    service.add_feedback(db, user.id, service.get_row(db, user.id), row["items"][0]["key"], "wrong")
    assert api.export_user_data(db, user.id)["feedback"][0]["verdict"] == "wrong"
    from agora.core import events
    events.publish(db, "user.deleted", {"user_id": user.id})
    db.flush()
    assert api.export_user_data(db, user.id)["report"] is None
    assert db.query(RosettaFeedback).count() == 0


def test_no_generation_without_ai_opt_in(client, db, setup, fake_llm, monkeypatch):
    user, _ = setup
    monkeypatch.setattr(service, "ai_opted_in", lambda db_, uid: False)
    script(fake_llm, [{"id": "W1", "explanation": "x"}])
    r = client.get("/v1/rosetta/report", headers=auth(user))
    assert r.status_code == 200 and r.json()["needs_ai_opt_in"] is True and r.json()["items"] == []
    assert client.post("/v1/rosetta/report/regenerate", headers=auth(user)).status_code == 403
    assert api.blind_spot_report(db, user.id) is None
    assert service.get_row(db, user.id) is None and len(fake_llm.responses) == 3  # the model was never asked


def test_real_opt_in_setting_is_read(db, make_user):
    from agora.modules.agents import runtime

    user = make_user()
    assert service.ai_opted_in(db, user.id) is False
    runtime.get_settings_row(db, user.id).ai_opt_in = True
    db.flush()
    assert service.ai_opted_in(db, user.id) is True
