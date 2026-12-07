from datetime import timedelta

import pytest
from fastapi import HTTPException

from agora.core import groups
from agora.core.ids import utcnow
from agora.modules.coldread import ai, service
from tests.conftest import auth

ABS = ("We measured protein folding rates in crowded cytoplasm-like solutions using stopped-flow fluorescence and found "
       "that crowding slows the slowest folding phase by a factor of three while leaving fast phases unchanged. " * 2).strip()
ANS = {"about": "protein folding speed", "found": "crowding slows one phase", "matters": "cells are crowded", "confused": "stopped-flow"}


@pytest.fixture
def world(db, make_user):
    author = make_user()
    readers = [make_user() for _ in range(4)]
    friend = make_user()
    groups.create_group(db, "lab", author.id, [friend.id])
    for u in [*readers, friend]:
        service.volunteer(db, u.id)
    db.commit()
    return author, readers, friend


def test_matching_excludes_group_and_author(db, world):
    author, _readers, friend = world
    out = service.submit(db, author.id, ABS, "t")
    assert out["seal_id"] and out["abstract_hash"]
    assert out["invited"] == 2
    invited = {a.reader_id for a in db.query(service.CRAssignment).all()}
    assert friend.id not in invited and author.id not in invited


def test_window_once_and_answer_rules(db, world):
    author, _r, _ = world
    service.submit(db, author.id, ABS)
    a = db.query(service.CRAssignment).first()
    rid = a.reader_id
    with pytest.raises(HTTPException):
        service.open_read(db, a.id, rid, False)
    r = service.open_read(db, a.id, rid, True)
    assert r["text"] == ABS
    with pytest.raises(HTTPException):  # never re-served
        service.open_read(db, a.id, rid, True)
    with pytest.raises(HTTPException) as e:  # window still open
        service.answer(db, a.id, rid, ANS)
    assert e.value.status_code == 403
    later = utcnow() + timedelta(seconds=61)
    service.answer(db, a.id, rid, ANS, now=later)
    with pytest.raises(HTTPException):
        service.answer(db, a.id, rid, ANS, now=later)


def test_author_view_assist_and_compare(db, world):
    author, _r, _ = world
    service.submit(db, author.id, ABS)
    a = db.query(service.CRAssignment).first()
    service.open_read(db, a.id, a.reader_id, True)
    service.answer(db, a.id, a.reader_id, ANS, now=utcnow() + timedelta(seconds=90))
    v = service.author_view(db, a.submission_id, author.id)
    assert v["readings"][0]["label"] == "Reader 1" and "reader_id" not in str(v["readings"][0])
    assert ai.compare(db, a.submission_id, author.id)["by"] == "heuristic"
    out = service.mark_helpful(db, v["readings"][0]["id"], author.id, True)
    assert out["assist_created"]
    from agora.modules.assists import api as assists

    assert assists.export_user_data(db, a.reader_id)["assists_received"]


def test_routes_ownership(client, db, world, make_user):
    author, readers, _ = world
    stranger = make_user()
    r = client.post("/v1/coldread/submissions", json={"abstract": ABS, "title": "x"}, headers=auth(author))
    assert r.status_code == 200, r.text
    sid = r.json()["id"]
    assert client.get(f"/v1/coldread/submissions/{sid}", headers=auth(stranger)).status_code == 404
    a = db.query(service.CRAssignment).first()
    other = next(u for u in readers if u.id != a.reader_id)
    assert client.post(f"/v1/coldread/reads/{a.id}/open", json={"ack_confidentiality": True}, headers=auth(other)).status_code == 404
    reader = next(u for u in readers if u.id == a.reader_id)
    assert client.get("/v1/coldread/invitations", headers=auth(reader)).json()[0]["assignment_id"] == a.id
    assert "text" not in client.get("/v1/coldread/invitations", headers=auth(reader)).json()[0]
    # review #19: after a reload the opened read comes back with its questions (never the text again)
    assert client.post(f"/v1/coldread/reads/{a.id}/open", json={"ack_confidentiality": True}, headers=auth(reader)).status_code == 200
    inv = next(i for i in client.get("/v1/coldread/invitations", headers=auth(reader)).json() if i["assignment_id"] == a.id)
    assert inv["status"] == "opened" and set(inv["questions"]) == set(service.QUESTIONS) and "text" not in inv
    assert inv["answer_deadline"]


def test_user_deleted(db, world):
    from agora.core import events

    author, _, _ = world
    service.submit(db, author.id, ABS)
    events.publish(db, "user.deleted", {"user_id": author.id})
    assert db.query(service.CRSubmission).count() == 0
