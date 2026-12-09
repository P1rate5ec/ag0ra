"""Audit H2/M2/M4/M13 (requests): the intro DM goes through the outbox, accept is idempotent, the pending pair is
unique in the database, "my interviews" is filtered in SQL, and missing moderation fails closed."""
import sys
import types

import pytest
from fastapi import HTTPException

from agora.core import sideeffects
from agora.core.models import EventLog
from agora.modules.requests import service
from agora.modules.requests.models import ConnectRequest, Interview, InterviewParticipant
from tests.conftest import auth


def _send(client, a, b):
    r = client.post("/v1/requests", json={"to_user_id": b.id}, headers=auth(a))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_double_accept_is_idempotent_one_dm_no_500(client, db, make_user, chat):
    a, b = make_user("A"), make_user("B")
    rid = _send(client, a, b)
    r1 = client.post(f"/v1/requests/{rid}/accept", headers=auth(b))
    r2 = client.post(f"/v1/requests/{rid}/accept", headers=auth(b))
    assert r1.status_code == 200 and r2.status_code == 200, r2.text
    assert r1.json()["interview"]["id"] == r2.json()["interview"]["id"]
    assert r2.json()["interview"]["conversation_id"] == r1.json()["interview"]["conversation_id"] is not None
    assert len(chat.called("open_dm")) == 1
    assert db.query(Interview).count() == 1
    assert client.post(f"/v1/requests/{rid}/decline", headers=auth(b)).status_code == 409


def test_chat_down_on_accept_still_connects_and_dm_opens_on_retry(client, db, make_user, chat, monkeypatch):
    a, b = make_user("A"), make_user("B")
    rid = _send(client, a, b)
    real = chat.open_dm

    def down(*a_, **k):
        raise ConnectionError("engine down")

    monkeypatch.setattr(chat, "open_dm", down)
    r = client.post(f"/v1/requests/{rid}/accept", headers=auth(b))
    assert r.status_code == 200, r.text  # the accept is not lost because chat is down
    iv = r.json()["interview"]
    assert iv["conversation_id"] is None
    monkeypatch.setattr(chat, "open_dm", real)
    db.expire_all()
    assert sideeffects.drain(db)["done"] == 1  # what the worker job does
    db.commit()
    rows = client.get("/v1/requests/interviews", headers=auth(a)).json()
    assert rows[0]["id"] == iv["id"] and rows[0]["conversation_id"]
    assert sideeffects.drain(db)["done"] == 0  # nothing left; a re-run opens no second DM
    assert service.accept(db, rid, b.id)[1].id == iv["id"]


def test_rolled_back_accept_opens_no_dm(db, make_user, chat):
    a, b = make_user("A"), make_user("B")
    req = service.create_request(db, a.id, b.id)
    db.commit()
    service.accept(db, req.id, b.id)
    db.rollback()  # the route failed after accept: nothing reaches the chat engine
    assert chat.called("open_dm") == []
    assert db.get(ConnectRequest, req.id).status == "pending"


def test_block_before_dm_opens_means_no_dm(db, make_user, chat):
    from agora.modules.moderation import service as mod

    a, b = make_user("A"), make_user("B")
    req = service.create_request(db, a.id, b.id)
    _req, iv = service.accept(db, req.id, b.id)
    mod.block(db, a.id, b.id)
    sideeffects.drain(db)
    assert chat.called("open_dm") == [] and db.get(Interview, iv.id).conversation_id is None


def test_pending_pair_unique_index_backs_the_check(db, make_user, monkeypatch):
    a, b = make_user("A"), make_user("B")
    service.create_request(db, a.id, b.id)
    db.commit()
    monkeypatch.setattr(service, "has_pending", lambda *x: False)  # as if a parallel request passed the check
    with pytest.raises(HTTPException) as e:
        service.create_request(db, b.id, a.id)
    assert e.value.status_code == 409
    db.commit()  # the session is still usable (savepoint)
    assert db.query(ConnectRequest).count() == 1


def test_my_interviews_filtered_by_participant_rows(client, db, make_user):
    a, b, c = make_user("A"), make_user("B"), make_user("C")
    rid = _send(client, a, b)
    iv = client.post(f"/v1/requests/{rid}/accept", headers=auth(b)).json()["interview"]
    db.expire_all()
    assert {p.user_id for p in db.query(InterviewParticipant).filter_by(interview_id=iv["id"])} == {a.id, b.id}
    assert [x["id"] for x in client.get("/v1/requests/interviews", headers=auth(a)).json()] == [iv["id"]]
    assert client.get("/v1/requests/interviews", headers=auth(c)).json() == []


def test_missing_moderation_fails_closed(client, make_user, monkeypatch):
    a, b = make_user("A"), make_user("B")
    pkg = types.ModuleType("agora.modules.moderation")
    pkg.__path__ = []  # a package with nothing in it: importing .api raises ImportError
    monkeypatch.setitem(sys.modules, "agora.modules.moderation", pkg)
    monkeypatch.delitem(sys.modules, "agora.modules.moderation.api", raising=False)
    assert client.post("/v1/requests", json={"to_user_id": b.id}, headers=auth(a)).status_code == 503


def test_gate_without_can_request_fails_closed(db, make_user, monkeypatch):
    from agora.modules.requests import gate

    a, b = make_user("A"), make_user("B")
    mod = types.ModuleType("agora.modules.moderation.api")
    monkeypatch.setitem(sys.modules, "agora.modules.moderation", types.ModuleType("agora.modules.moderation"))
    monkeypatch.setitem(sys.modules, "agora.modules.moderation.api", mod)
    with pytest.raises(HTTPException) as e:
        gate.folder_for(db, a.id, b.id)
    assert e.value.status_code == 503


def test_reconcile_requeues_interviews_without_dm(db, make_user, chat, monkeypatch):
    from agora.modules.requests import api

    a, b = make_user("A"), make_user("B")
    req = service.create_request(db, a.id, b.id)
    _r, iv = service.accept(db, req.id, b.id)
    monkeypatch.setattr(sideeffects, "MAX_ATTEMPTS", 1)
    monkeypatch.setattr(chat, "open_dm", lambda *x: (_ for _ in ()).throw(ConnectionError("down")))
    assert sideeffects.drain(db)["dead"] == 1
    monkeypatch.undo()
    assert api.reconcile_intro_dms(db) == 1
    sideeffects.drain(db)
    assert db.get(Interview, iv.id).conversation_id
    assert db.query(EventLog).filter(EventLog.type == "request.intro_opened").count() == 1
