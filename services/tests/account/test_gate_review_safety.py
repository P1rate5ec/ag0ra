"""Review safety #7 and #8: the age gate fails closed without a request, the front desk's optional principal passes
its request on, and an owned AI agent passes the gate only while its owner has passed the age check."""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from agora.core import auth as A
from tests.conftest import auth


def test_unchecked_human_without_a_request_is_refused(db, make_user):
    u = make_user("Unchecked", age_checked=False, adult_confirmed=False)
    with pytest.raises(HTTPException) as e:
        A._principal(f"Bearer dev:{u.id}", db, allow_banned=False, request=None)
    assert e.value.status_code == 403 and e.value.detail == A.AGE_CHECK_DETAIL  # before: allowed


def test_unchecked_human_is_refused_by_the_front_desk(client, db, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_FEATURES_ENABLED", "all")  # the front desk is off at launch
    u = make_user("Unchecked", age_checked=False, adult_confirmed=False)
    r = client.post("/v1/frontdesk/public/nonexistent/ask", json={"text": "hi"}, headers=auth(u))
    assert r.status_code == 403 and "age check" in r.text  # before: reached the route (404)


def test_agent_of_an_unchecked_owner_is_refused(client, db, make_user):
    owner = make_user("Owner", age_checked=False, adult_confirmed=False)
    bot = make_user("Bot", is_agent=True, owner_user_id=owner.id)
    assert client.get("/v1/notifications", headers=auth(bot)).status_code == 403  # before: 200
    owner.age_checked = True
    db.commit()
    assert client.get("/v1/notifications", headers=auth(bot)).status_code == 200


def test_agent_of_a_deleted_or_missing_owner_is_refused_and_ownerless_agents_still_work(client, db, make_user):
    ghost = make_user("Ghost", is_agent=True, owner_user_id="no-such-user")
    assert client.get("/v1/notifications", headers=auth(ghost)).status_code == 403
    group_agent = make_user("Group agent", is_agent=True)
    assert client.get("/v1/notifications", headers=auth(group_agent)).status_code == 200
