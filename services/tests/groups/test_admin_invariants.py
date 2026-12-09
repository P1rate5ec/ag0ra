"""Kimi M1 remainder: last-admin transitions re-read state and re-check the acting admin (SQLite logic proofs;
the concurrent versions run on Postgres in tests/pg/test_kprivacy_concurrency.py)."""
import pytest
from fastapi import HTTPException

from agora.core import groups as core
from agora.modules.groups import service


def _group(db, make_user, admins: int, members: int = 0):
    users = [make_user(f"u{i}") for i in range(admins + members)]
    g = core.create_group(db, "g", users[0].id, [u.id for u in users[1:]])
    for u in users[1:admins]:
        core.membership(db, g.id, u.id).role = "admin"
    db.flush()
    return g, users


def test_demoted_admin_cannot_act_on_a_stale_authorisation(db, make_user):
    g, (a, b, _c) = _group(db, make_user, admins=2, members=1)
    service.change_role(db, g, b.id, "member", actor_id=a.id)
    with pytest.raises(HTTPException) as exc:  # b passed the route's admin check before being demoted
        service.change_role(db, g, a.id, "member", actor_id=b.id)
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException):
        service.remove(db, g, b.id, a.id)
    assert service._admin_ids(db, g.id) == [a.id]


def test_last_admin_cannot_be_demoted_or_leave(db, make_user):
    g, (a, b) = _group(db, make_user, admins=1, members=1)
    with pytest.raises(HTTPException) as exc:
        service.change_role(db, g, a.id, "member", actor_id=a.id)
    assert exc.value.status_code == 409
    with pytest.raises(HTTPException):
        service.leave(db, g, a.id)
    service.change_role(db, g, b.id, "admin", actor_id=a.id)
    service.leave(db, g, a.id)
    assert service._admin_ids(db, g.id) == [b.id]


def test_role_change_works_on_a_stale_loaded_row(db, make_user):
    g, (a, b) = _group(db, make_user, admins=2)
    row = core.membership(db, g.id, b.id)  # loaded before the change, as the route's admin check does
    service.change_role(db, g, b.id, "member", actor_id=a.id)
    assert row.role == "member" and service._admin_ids(db, g.id) == [a.id]
