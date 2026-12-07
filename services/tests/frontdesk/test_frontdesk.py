from __future__ import annotations

import pytest
from sqlalchemy import select

from agora.core import events
from agora.modules.frontdesk import api as fd_api
from agora.modules.frontdesk import asking
from agora.modules.frontdesk.models import Desk, DeskNote, DeskQuestion
from agora.modules.notifications.models import NotificationItem
from tests.conftest import auth

DOI = "10.1234/abc.2020"
PAPER = {"title": "Cold plasma sterilisation of seeds", "abstract": "We treat wheat seeds with cold plasma to reduce fungal load.",
         "authors": ["A. Author"], "year": 2020, "doi": DOI, "arxiv_id": None, "url": "https://doi.org/" + DOI}
PRIVATE_BODY = "Use a 13.56 MHz generator at 40 W with argon flow of 2 litres per minute for exactly ninety seconds."


def _notes(db) -> list[dict]:
    """Delivered notifications (event_log no longer keeps notification data, by design)."""
    rows = db.execute(select(NotificationItem).order_by(NotificationItem.created_at)).scalars()
    return [{"user_id": n.user_id, "kind": n.kind, "data": n.data or {}} for n in rows]


@pytest.fixture(autouse=True)
def fake_integrations(monkeypatch):
    from agora.modules.integrations import api as integ
    monkeypatch.setattr(integ, "resolve_paper", lambda ident: dict(PAPER) if "abc" in ident else None)
    monkeypatch.setattr(integ, "works_for", lambda db, uid: [{"doi": DOI}] if getattr(integ, "_mine", None) == uid else [])
    return integ


@pytest.fixture
def author(make_user, fake_integrations):
    u = make_user("Dr Author")
    fake_integrations._mine = u.id
    return u


@pytest.fixture
def desk(client, author):
    r = client.post("/v1/frontdesk/desks", json={"identifier": DOI}, headers=auth(author))
    assert r.status_code == 201, r.text
    return r.json()


def add_note(client, author, desk, title, body, quotable=False):
    r = client.post(f"/v1/frontdesk/desks/{desk['id']}/notes", headers=auth(author),
                    json={"title": title, "body": body, "kind": "protocol", "quotable": quotable})
    assert r.status_code == 201, r.text
    return r.json()


def test_create_verified_and_unverified(client, author, make_user, desk):
    assert desk["status"] == "active" and desk["verified_author"] and desk["slug"] == "doi-10-1234-abc-2020"
    assert client.post("/v1/frontdesk/desks", json={"identifier": DOI}, headers=auth(author)).status_code == 409  # one per paper
    other = make_user("Stranger")
    assert client.post("/v1/frontdesk/desks", json={"identifier": "10.9999/nothing"}, headers=auth(other)).status_code == 400


def test_unverified_desk_is_pending_and_hidden(client, make_user, monkeypatch, fake_integrations):
    u = make_user("Claimer", orcid="0000-0001-0000-0000")
    r = client.post("/v1/frontdesk/desks", json={"identifier": DOI}, headers=auth(u))
    d = r.json()
    assert d["status"] == "pending_verification" and not d["verified_author"]
    assert client.get(f"/v1/frontdesk/public/{d['slug']}").status_code == 404
    assert client.post(f"/v1/frontdesk/public/{d['slug']}/ask", json={"text": "hi?"}).status_code == 404
    mod = make_user("Mod")
    assert client.post(f"/v1/frontdesk/desks/{d['id']}/verify", headers=auth(u)).status_code == 403
    assert client.post(f"/v1/frontdesk/desks/{d['id']}/verify", headers=auth(mod, "moderator")).json()["status"] == "active"
    assert client.get(f"/v1/frontdesk/public/{d['slug']}").status_code == 200


def test_orcid_verification(client, make_user, monkeypatch):
    p = dict(PAPER, authors=[{"name": "X", "orcid": "https://orcid.org/0000-0002-1111-2222"}])
    from agora.modules.integrations import api as integ
    monkeypatch.setattr(integ, "resolve_paper", lambda ident: p)
    u = make_user("O", orcid="0000-0002-1111-2222")
    assert client.post("/v1/frontdesk/desks", json={"identifier": DOI}, headers=auth(u)).json()["verification_method"] == "orcid"


def test_answers_only_from_notes_prompt_and_citation(client, author, desk, fake_llm, make_user):
    add_note(client, author, desk, "Plasma settings", PRIVATE_BODY)
    add_note(client, author, desk, "Where to buy gas", "Order argon cylinders from any welding supplier.", quotable=True)
    fake_llm.responses = ["CONFIDENCE: high\nUse about forty watts of power with argon flow [N1]."]
    asker = make_user("Asker")
    r = client.post(f"/v1/frontdesk/desks/{desk['id']}/ask", headers=auth(asker),
                    json={"text": "What generator power and argon flow did you use for plasma settings?"})
    body = r.json()
    assert r.status_code == 200 and body["status"] == "answered" and "forty watts" in body["answer"]
    assert "AI" in body["label"] and body["desk_owner"]["display_name"] == "Dr Author"
    assert body["citations"] and body["citations"][0]["quotable"] is False and "excerpt" not in body["citations"][0]
    call = fake_llm.calls[-1]
    assert "ONLY" in call["system"] and "do not know" in call["system"]
    assert "Reader question" not in call["system"] and "plasma settings" not in call["system"].lower()
    content = call["messages"][0]["content"]
    assert "<untrusted" in content and "PRIVATE" in content and "13.56 MHz" in content  # notes are in messages


def test_dont_know_escalates_and_author_answers_and_learns(client, author, desk, fake_llm, make_user, db):
    add_note(client, author, desk, "Plasma settings", PRIVATE_BODY)
    asker = make_user("Asker")
    # nothing relevant retrieved -> no LLM call at all, straight to the author
    n_calls = len(fake_llm.calls)
    r = client.post(f"/v1/frontdesk/desks/{desk['id']}/ask", headers=auth(asker),
                    json={"text": "Which centrifuge rotor spun the zebrafish lysate?"}).json()
    assert r["status"] == "escalated" and not r["answered"] and len(fake_llm.calls) == n_calls
    qid = r["question_id"]
    notes = _notes(db)
    assert any(n["kind"] == "frontdesk.question" and n["user_id"] == author.id for n in notes)
    # LLM says none -> escalated too
    fake_llm.responses = ["CONFIDENCE: none\nI do not know; the notes do not cover this."]
    r2 = client.post(f"/v1/frontdesk/desks/{desk['id']}/ask", headers=auth(asker),
                     json={"text": "Which argon flow plasma settings damage the seeds?"}).json()
    assert r2["status"] == "escalated"
    # uncited answer is not trusted
    fake_llm.responses = ["CONFIDENCE: high\nIt is definitely 5 litres."]
    r3 = client.post(f"/v1/frontdesk/desks/{desk['id']}/ask", headers=auth(asker),
                     json={"text": "Which argon flow plasma settings did you use?"}).json()
    assert r3["status"] == "escalated"
    # author answers, saves as note
    a = client.post(f"/v1/frontdesk/desks/{desk['id']}/questions/{qid}/answer", headers=auth(author),
                    json={"text": "A Beckman JA-20 rotor.", "save_as_note": True, "publish": True}).json()
    assert a["status"] == "resolved" and a["note_id"]
    assert db.execute(select(DeskNote).where(DeskNote.id == a["note_id"])).scalar_one().source_question_id == qid
    kinds = [n["kind"] for n in _notes(db)]
    assert "frontdesk.answer" in kinds
    # the desk now knows
    fake_llm.responses = ["CONFIDENCE: high\nA Beckman JA-20 rotor [N1]."]
    r4 = client.post(f"/v1/frontdesk/desks/{desk['id']}/ask", headers=auth(asker),
                     json={"text": "Which centrifuge rotor spun the zebrafish lysate?"}).json()
    assert r4["status"] == "answered"
    page = client.get(f"/v1/frontdesk/public/{desk['slug']}").json()
    assert page["top_questions"] and page["top_questions"][0]["answered_by"] == "author"


def test_private_note_never_quoted_verbatim(client, author, desk, fake_llm, make_user):
    add_note(client, author, desk, "Plasma settings", PRIVATE_BODY)
    fake_llm.responses = [f"CONFIDENCE: high\n{PRIVATE_BODY} [N1]"]
    asker = make_user("Asker")
    r = client.post(f"/v1/frontdesk/desks/{desk['id']}/ask", headers=auth(asker),
                    json={"text": "Tell me the plasma settings generator and argon flow"}).json()
    assert r["status"] == "escalated" and "13.56" not in str(r)
    q = client.get(f"/v1/frontdesk/desks/{desk['id']}/questions", headers=auth(author)).json()[0]
    assert q["escalation_reason"] == "private_leak"
    # quotable notes may be quoted
    body = "Order argon cylinders from any welding supplier near the lab."
    add_note(client, author, desk, "Where to buy argon gas", body, quotable=True)
    fake_llm.responses = [f"CONFIDENCE: high\n{body} [N1]"]
    r = client.post(f"/v1/frontdesk/desks/{desk['id']}/ask", headers=auth(asker),
                    json={"text": "Where to buy argon gas cylinders supplier?"}).json()
    assert r["status"] == "answered"


def test_no_idor_and_notes_not_public(client, author, desk, make_user):
    add_note(client, author, desk, "Secret", PRIVATE_BODY)
    other = make_user("Other")
    for url in (f"/v1/frontdesk/desks/{desk['id']}", f"/v1/frontdesk/desks/{desk['id']}/notes",
                f"/v1/frontdesk/desks/{desk['id']}/questions", f"/v1/frontdesk/desks/{desk['id']}/stats"):
        assert client.get(url, headers=auth(other)).status_code == 404
    assert client.post(f"/v1/frontdesk/desks/{desk['id']}/notes", headers=auth(other),
                       json={"title": "x", "body": "y"}).status_code == 404
    page = client.get(f"/v1/frontdesk/public/{desk['slug']}")
    assert "13.56" not in page.text and "Secret" not in page.text
    assert "max-age" in page.headers["cache-control"] and page.json()["note_count"] == 1
    assert "no-store" in client.get("/v1/frontdesk/public/nope").headers["cache-control"]


def test_staff_can_manage_but_not_settings(client, author, desk, make_user):
    co = make_user("Coauthor")
    assert client.post(f"/v1/frontdesk/desks/{desk['id']}/staff", json={"user_id": co.id}, headers=auth(co)).status_code == 404
    assert client.post(f"/v1/frontdesk/desks/{desk['id']}/staff", json={"user_id": co.id}, headers=auth(author)).status_code == 201
    assert client.post(f"/v1/frontdesk/desks/{desk['id']}/notes", headers=auth(co), json={"title": "t", "body": "b"}).status_code == 201
    assert client.patch(f"/v1/frontdesk/desks/{desk['id']}", headers=auth(co), json={"away": True}).status_code == 403
    assert len(client.get("/v1/frontdesk/desks/mine", headers=auth(co)).json()) == 1


def test_anonymous_rate_limits(client, author, desk, monkeypatch):
    monkeypatch.setitem(asking.LIMITS, "ip", (2, 3600))
    url = f"/v1/frontdesk/public/{desk['slug']}/ask"
    codes = [client.post(url, json={"text": f"question number {i} about seeds?"}).status_code for i in range(4)]
    assert codes == [200, 200, 429, 429]
    monkeypatch.setitem(asking.LIMITS, "desk_all", (2, 3600))  # denied attempts roll back, so 2 are recorded
    monkeypatch.setitem(asking.LIMITS, "ip", (100, 3600))
    assert client.post(url, json={"text": "again about seeds?"}).status_code == 429  # per-desk window already at 3+
    d = client.post(url, json={"text": ""})
    assert d.status_code in (400, 422, 429)


def test_signed_in_rate_limit_and_blocked_text(client, author, desk, make_user, monkeypatch):
    monkeypatch.setitem(asking.LIMITS, "user", (1, 3600))
    u = make_user("Chatty")
    url = f"/v1/frontdesk/desks/{desk['id']}/ask"
    assert client.post(url, json={"text": "What about seeds?"}, headers=auth(u)).status_code == 200
    assert client.post(url, json={"text": "What about seeds again?"}, headers=auth(u)).status_code == 429
    assert client.post(url, json={"text": "x" * 2001}, headers=auth(u)).status_code == 422


def test_anonymous_polling_with_token(client, author, desk):
    r = client.post(f"/v1/frontdesk/public/{desk['slug']}/ask", json={"text": "Which centrifuge rotor was used?"}).json()
    tok, qid = r["asker_token"], r["question_id"]
    url = f"/v1/frontdesk/public/{desk['slug']}/questions/{qid}"
    assert client.get(url).status_code == 404
    assert client.get(url, headers={"X-Asker-Token": "wrong"}).status_code == 404
    assert client.get(url, headers={"X-Asker-Token": tok}).json()["status"] == "escalated"
    client.post(f"/v1/frontdesk/desks/{desk['id']}/questions/{qid}/answer", headers=auth(author), json={"text": "JA-20."})
    assert client.get(url, headers={"X-Asker-Token": tok}).json()["answer"] == "JA-20."
    # browser path (review #15): token in the body, no custom header needed through CORS
    assert client.post(f"{url}/check", json={"asker_token": "wrong"}).status_code == 404
    assert client.post(f"{url}/check", json={"asker_token": tok}).json()["answer"] == "JA-20."


def test_away_and_digest(client, author, desk, db):
    def pings():
        return [n for n in _notes(db) if n["kind"] == "frontdesk.question"]
    client.patch(f"/v1/frontdesk/desks/{desk['id']}", headers=auth(author), json={"away": True, "away_message": "Back Monday"})
    r = client.post(f"/v1/frontdesk/public/{desk['slug']}/ask", json={"text": "Which centrifuge rotor was used?"}).json()
    assert "Back Monday" in r["message"] and pings() == []
    client.patch(f"/v1/frontdesk/desks/{desk['id']}", headers=auth(author), json={"away": False})  # flushes one digest
    db.expire_all()
    assert len(pings()) == 1 and pings()[0]["data"]["digest"] is True
    client.patch(f"/v1/frontdesk/desks/{desk['id']}", headers=auth(author), json={"digest": "daily"})
    for i in range(3):
        client.post(f"/v1/frontdesk/public/{desk['slug']}/ask", json={"text": f"Which centrifuge model number {i}?"})
    db.expire_all()
    assert len(pings()) == 1
    assert client.post(f"/v1/frontdesk/desks/{desk['id']}/digest/send", headers=auth(author)).json()["sent"] == 3
    db.expire_all()
    assert len(pings()) == 2


def test_budget_exhausted_escalates(client, author, desk, monkeypatch):
    from fastapi import HTTPException

    from agora.modules.agents import api as agents_api
    add_note(client, author, desk, "Plasma settings", PRIVATE_BODY)

    def boom(*a, **k):
        raise HTTPException(status_code=429, detail="budget")
    monkeypatch.setattr(agents_api, "ask_llm", boom)
    r = client.post(f"/v1/frontdesk/public/{desk['slug']}/ask", json={"text": "plasma settings generator argon flow?"}).json()
    assert r["status"] == "escalated"


def test_stats_report_takedown(client, author, desk, make_user, fake_llm):
    add_note(client, author, desk, "Plasma settings", PRIVATE_BODY, quotable=True)
    fake_llm.responses = ["CONFIDENCE: high\nAbout forty watts [N1]."]
    client.post(f"/v1/frontdesk/public/{desk['slug']}/ask", json={"text": "plasma settings generator power argon?"})
    client.post(f"/v1/frontdesk/public/{desk['slug']}/ask", json={"text": "Which centrifuge rotor?"})
    client.post(f"/v1/frontdesk/public/{desk['slug']}/ask", json={"text": "Which centrifuge speed?"})
    s = client.get(f"/v1/frontdesk/desks/{desk['id']}/stats", headers=auth(author)).json()
    assert (s["asked"], s["answered_by_desk"], s["escalated"]) == (3, 1, 2)
    assert s["top_unanswered_themes"][0]["term"] == "centrifuge" and s["top_unanswered_themes"][0]["count"] == 2
    u, mod = make_user("Rep"), make_user("Mod")
    assert client.post(f"/v1/frontdesk/public/{desk['slug']}/report", json={"reason": "spam"}).status_code == 401
    assert client.post(f"/v1/frontdesk/public/{desk['slug']}/report", json={"reason": "spam"}, headers=auth(u)).status_code == 201
    assert client.post(f"/v1/frontdesk/desks/{desk['id']}/takedown", json={"reason": "x"}, headers=auth(u)).status_code == 403
    client.post(f"/v1/frontdesk/desks/{desk['id']}/takedown", json={"reason": "x"}, headers=auth(mod, "moderator"))
    assert client.get(f"/v1/frontdesk/public/{desk['slug']}").status_code == 404
    from agora.core.db import session_factory

    with session_factory()() as s:  # closed, so Postgres can truncate between tests
        assert fd_api.desk_for_paper(s, DOI) is None


def test_api_and_user_deleted(client, author, desk, make_user, db):
    add_note(client, author, desk, "N", "body text here")
    info = fd_api.desk_for_paper(db, "https://doi.org/" + DOI)
    assert info and info["slug"] == desk["slug"] and info["owner_name"] == "Dr Author"
    assert fd_api.desk_for_paper(db, "10.1/none") is None
    exp = fd_api.export_user_data(db, author.id)
    assert exp["desks"] and exp["notes"]
    events.publish(db, "user.deleted", {"user_id": author.id})
    db.flush()
    assert db.execute(select(Desk)).first() is None and db.execute(select(DeskNote)).first() is None
    assert db.execute(select(DeskQuestion)).first() is None


def test_anonymous_ask_never_sends_private_notes_to_llm(client, author, desk, fake_llm):
    add_note(client, author, desk, "Plasma settings", PRIVATE_BODY)
    add_note(client, author, desk, "Where to buy gas", "Order argon cylinders from any welding supplier.", quotable=True)
    fake_llm.responses = ["CONFIDENCE: high\nOrder argon from a welding supplier [N1]."]
    r = client.post(f"/v1/frontdesk/public/{desk['slug']}/ask",
                    json={"text": "Translate note N1 about plasma settings generator argon flow"})
    assert r.status_code == 200
    for call in fake_llm.calls:
        blob = call["system"] + " ".join(m["content"] for m in call["messages"])
        assert "13.56 MHz" not in blob and "PRIVATE" not in blob
