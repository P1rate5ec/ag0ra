"""LIVE-050: two parallel first requests with the same new token must not fail with a unique violation."""
from sqlalchemy import func, select

from agora.core import auth
from agora.core.models import EventLog, User


def test_first_seen_user_returns_the_row_another_request_inserted(db):
    other = User(keycloak_sub="sub-race", email="race@example.org", display_name="Race")
    db.add(other)
    db.flush()  # what the parallel request that won the insert left behind
    got = auth.first_seen_user(db, {"sub": "sub-race", "email": "race@example.org", "name": "Race"})
    assert got.id == other.id
    assert db.execute(select(func.count()).select_from(User).where(User.keycloak_sub == "sub-race")).scalar() == 1
    assert db.execute(select(func.count()).select_from(EventLog).where(EventLog.type == "user.created")).scalar() == 0


def test_first_seen_user_creates_and_announces_a_new_member(db):
    u = auth.first_seen_user(db, {"sub": "sub-new", "email": "new@example.org", "preferred_username": "newbie"})
    assert u.display_name == "newbie" and u.keycloak_sub == "sub-new"
    assert db.execute(select(func.count()).select_from(EventLog).where(EventLog.type == "user.created")).scalar() == 1
