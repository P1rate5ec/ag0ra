from datetime import timedelta

from sqlalchemy import select

from agora.core import groups as cg
from agora.core.ids import utcnow
from agora.modules.surveys.models import SurveyResponse, SurveyStart
from tests.conftest import auth

CONSENT = "This survey studies lab notebook habits. Answers are anonymous; withdraw any time before it closes."
QUESTIONS = [
    {"type": "single", "text": "Do you use an electronic lab notebook?", "options": ["yes", "no"]},
    {"type": "scale", "text": "How satisfied are you?", "min": 1, "max": 5},
    {"type": "attention", "text": "Pick 'blue' to show you are reading", "options": ["red", "blue"], "expected": "blue"},
    {"type": "text", "text": "Anything else?", "required": False},
]


def _old(make_user, name, **kw):
    return make_user(name, created_at=utcnow() - timedelta(days=30), **kw)


def _opt_in(client, user, interests=("bioinformatics",)):
    r = client.put("/v1/surveys/prefs", json={"opted_in": True, "interests": list(interests)}, headers=auth(user))
    assert r.status_code == 200, r.text


def _draft(client, owner, **extra):
    body = {"title": "Lab notebooks", "questions": QUESTIONS, "consent_text": CONSENT,
            "targeting": {"topics": ["Bioinformatics"]}, **extra}
    r = client.post("/v1/surveys", json=body, headers=auth(owner))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _fund(db, owner_id, amount=500):
    from agora.modules.payments import api as pay
    w = pay.get_or_create_wallet(db, "user", owner_id, "CAD")
    pay.credit_wallet(db, w["wallet_id"], amount, "test top-up", f"test:{owner_id}:{amount}")
    db.commit()


def _backdate_start(db, sid):
    for st in db.execute(select(SurveyStart).where(SurveyStart.survey_id == sid)).scalars():
        st.started_at = utcnow() - timedelta(minutes=5)
    db.commit()


def _answer(client, db, user, sid, single="yes", scale=4, attention="blue", text=None):
    r = client.get(f"/v1/surveys/{sid}/take", headers=auth(user))
    assert r.status_code == 200, r.text
    _backdate_start(db, sid)
    answers = {"q1": single, "q2": scale, "q3": attention}
    if text:
        answers["q4"] = text
    r = client.post(f"/v1/surveys/{sid}/answers", json={"consent": True, "answers": answers}, headers=auth(user))
    assert r.status_code == 200, r.text


def test_paid_publish_needs_payment_then_goes_live(client, db, make_user):
    owner = _old(make_user, "owner")
    sid = _draft(client, owner)
    r = client.post(f"/v1/surveys/{sid}/publish", headers=auth(owner))
    assert r.status_code == 402, r.text
    assert r.json()["checkout"]["url"] and r.json()["price_minor"] == 500
    _fund(db, owner.id)
    r = client.post(f"/v1/surveys/{sid}/publish", headers=auth(owner))
    assert r.status_code == 200, r.text
    assert client.get(f"/v1/surveys/{sid}", headers=auth(owner)).json()["paid"] is True


def test_publish_requires_consent_text(client, db, make_user):
    owner = _old(make_user, "owner")
    sid = _draft(client, owner, consent_text="")
    _fund(db, owner.id)
    assert client.post(f"/v1/surveys/{sid}/publish", headers=auth(owner)).status_code == 400


def test_targeting_opt_in_and_aggregate_only_results(client, db, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_SURVEYS_PRICE_MINOR", "0")
    owner = _old(make_user, "owner")
    sid = _draft(client, owner, min_k=5)
    assert client.post(f"/v1/surveys/{sid}/publish", headers=auth(owner)).status_code == 200

    not_opted = _old(make_user, "quiet")
    other_field = _old(make_user, "astro")
    _opt_in(client, other_field, ["astronomy"])
    new_account = make_user("new")
    _opt_in(client, new_account)
    for u in (not_opted, other_field, new_account):
        assert client.get("/v1/surveys/available", headers=auth(u)).json() == []
        assert client.get(f"/v1/surveys/{sid}/take", headers=auth(u)).status_code == 404

    people = [_old(make_user, f"r{i}") for i in range(7)]
    for u in people:
        _opt_in(client, u)
    assert [s["id"] for s in client.get("/v1/surveys/available", headers=auth(people[0])).json()] == [sid]
    view = client.get(f"/v1/surveys/{sid}/take", headers=auth(people[0])).json()
    assert "owner" not in str(view) and owner.display_name not in str(view)
    assert all("expected" not in q for q in view["questions"])

    for i, u in enumerate(people[:4]):
        _answer(client, db, u, sid, single="yes" if i < 3 else "no")
    r = client.get(f"/v1/surveys/{sid}/results", headers=auth(owner)).json()
    assert r["released"] is False and "responses" not in r

    _answer(client, db, people[4], sid, single="yes", attention="red")  # fails the attention check: excluded
    _answer(client, db, people[5], sid, single="yes", text="paper is fine")
    assert client.get(f"/v1/surveys/{sid}/results", headers=auth(owner)).json()["released"] is True
    r = client.get(f"/v1/surveys/{sid}/results", headers=auth(owner)).json()
    assert r["responses"] == 5
    q1 = {o["option"]: o for o in r["questions"][0]["options"]}
    assert q1["yes"]["count"] == 4 and q1["no"]["count"] is None  # 1 "no" is a small cell
    # Batch release: a 7th answer does not change what the owner sees until the next batch of 5.
    _answer(client, db, people[6], sid, single="no")
    assert client.get(f"/v1/surveys/{sid}/results", headers=auth(owner)).json()["responses"] == 5

    # Stored answers carry no user id.
    row = db.execute(select(SurveyResponse)).scalars().first()
    assert not any(u.id in str(row.answers) + row.respondent_tag for u in people)
    # Others cannot read results; one answer per person.
    assert client.get(f"/v1/surveys/{sid}/results", headers=auth(people[0])).status_code == 404
    assert client.get(f"/v1/surveys/{sid}/take", headers=auth(people[0])).status_code == 409


def test_too_fast_answer_rejected_and_agents_blocked(client, db, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_SURVEYS_PRICE_MINOR", "0")
    owner = _old(make_user, "owner")
    sid = _draft(client, owner)
    client.post(f"/v1/surveys/{sid}/publish", headers=auth(owner))
    u = _old(make_user, "fast")
    _opt_in(client, u)
    client.get(f"/v1/surveys/{sid}/take", headers=auth(u))
    r = client.post(f"/v1/surveys/{sid}/answers", json={"consent": True, "answers": {"q1": "yes", "q2": 3, "q3": "blue"}},
                    headers=auth(u))
    assert r.status_code == 400 and "too fast" in r.text
    bot = _old(make_user, "bot", is_agent=True, owner_user_id=u.id)
    assert client.get(f"/v1/surveys/{sid}/take", headers=auth(bot)).status_code in (403, 404)


def test_withdraw_close_export_and_delete(client, db, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_SURVEYS_PRICE_MINOR", "0")
    owner = _old(make_user, "owner")
    sid = _draft(client, owner, min_k=5, raw_export=True)
    client.post(f"/v1/surveys/{sid}/publish", headers=auth(owner))
    people = [_old(make_user, f"r{i}") for i in range(6)]
    for u in people:
        _opt_in(client, u)
        _answer(client, db, u, sid, text="=HYPERLINK(evil)" if u is people[0] else None)
    assert client.delete(f"/v1/surveys/{sid}/answers/mine", headers=auth(people[5])).json()["status"] == "withdrawn"
    assert client.get(f"/v1/surveys/{sid}/export", headers=auth(owner)).status_code == 409  # not closed yet
    client.post(f"/v1/surveys/{sid}/close", headers=auth(owner))
    assert client.delete(f"/v1/surveys/{sid}/answers/mine", headers=auth(people[4])).status_code == 409
    r = client.get(f"/v1/surveys/{sid}/export?format=csv", headers=auth(owner))
    assert r.status_code == 200 and r.text.count("\n") == 6  # header + 5 rows
    assert "'=HYPERLINK" in r.text and "q3" not in r.text.splitlines()[0]
    j = client.get(f"/v1/surveys/{sid}/export", headers=auth(owner)).json()
    assert j["survey"]["consent_text"] == CONSENT and len(j["rows"]) == 5
    assert client.delete(f"/v1/surveys/{sid}", headers=auth(owner)).status_code == 204
    assert db.execute(select(SurveyResponse)).first() is None


def test_group_poll_free_and_hidden_until_closed(client, db, make_user):
    admin = make_user("admin")
    gid = cg.create_group(db, "Lab", admin.id).id
    members = [make_user(f"m{i}") for i in range(3)]
    for m in members:
        cg.add_member(db, gid, m.id)
    outsider = make_user("out")
    db.commit()
    r = client.post("/v1/surveys", json={"audience": "group", "group_id": gid, "title": "Lunch?",
                                         "questions": [QUESTIONS[0]]}, headers=auth(admin))
    sid = r.json()["id"]
    assert client.post(f"/v1/surveys/{sid}/publish", headers=auth(admin)).status_code == 200
    assert client.get(f"/v1/surveys/{sid}/take", headers=auth(outsider)).status_code == 404
    for m in members:
        client.get(f"/v1/surveys/{sid}/take", headers=auth(m))
        _backdate_start(db, sid)
        assert client.post(f"/v1/surveys/{sid}/answers", json={"answers": {"q1": "yes"}},
                           headers=auth(m)).status_code == 200
    assert client.get(f"/v1/surveys/{sid}/results", headers=auth(admin)).json()["released"] is False
    client.post(f"/v1/surveys/{sid}/close", headers=auth(admin))
    r = client.get(f"/v1/surveys/{sid}/results", headers=auth(admin)).json()
    assert r["released"] is True and r["questions"][0]["options"][0]["count"] == 3


def test_reports_pause_and_user_deletion(client, db, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_SURVEYS_PRICE_MINOR", "0")
    owner = _old(make_user, "owner")
    sid = _draft(client, owner)
    client.post(f"/v1/surveys/{sid}/publish", headers=auth(owner))
    people = [_old(make_user, f"r{i}") for i in range(3)]
    for u in people:
        _opt_in(client, u)
    _answer(client, db, people[0], sid)
    for u in people:
        assert client.post(f"/v1/surveys/{sid}/report", json={"reason": "spam"}, headers=auth(u)).status_code == 200
    assert client.get(f"/v1/surveys/{sid}", headers=auth(owner)).json()["status"] == "paused"

    from agora.modules.surveys import api
    exported = api.export_user_data(db, people[0].id)
    assert exported["my_answers"][0]["survey_id"] == sid
    api.delete_user_data(db, people[0].id)
    api.delete_user_data(db, owner.id)
    db.commit()
    assert db.execute(select(SurveyResponse)).first() is None
    assert client.get(f"/v1/surveys/{sid}", headers=auth(owner)).status_code == 404


def test_reach_is_a_coarse_bucket(client, db, make_user):
    owner = _old(make_user, "owner")
    sid = _draft(client, owner)
    for i in range(3):
        _opt_in(client, _old(make_user, f"r{i}"))
    assert client.get(f"/v1/surveys/{sid}/reach", headers=auth(owner)).json()["reach"] == "fewer than 25"
