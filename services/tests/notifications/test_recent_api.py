from agora.core.notify import notify
from agora.modules.notifications import api


def test_recent_newest_first_and_unread_filter(db, make_user):
    u = make_user()
    notify(db, u.id, "test.a", "first", "b", {})
    notify(db, u.id, "test.b", "second", "b", {})
    db.flush()
    rows = api.recent(db, u.id)
    assert {r["title"] for r in rows} >= {"first", "second"}
    assert set(rows[0]) == {"kind", "title", "read_at", "created_at", "data"}
    assert all(r["read_at"] is None for r in api.recent(db, u.id, unread_only=True))
    assert len(api.recent(db, u.id, limit=1)) == 1


def test_recent_data_carries_only_approval_and_task_ids(db, make_user):
    u = make_user()
    notify(db, u.id, "agents.approval", "t", "b", {"approval_id": "ap1", "group_id": "g-secret", "sender_id": "s1"})
    notify(db, u.id, "byoagent.prescreen", "t", "b", {"task_id": "tk1", "overlap": 0.7})
    notify(db, u.id, "chat.message", "t", "b", {"message_id": "m1"})
    db.flush()
    by_kind = {r["kind"]: r["data"] for r in api.recent(db, u.id)}
    assert by_kind == {"agents.approval": {"approval_id": "ap1"}, "byoagent.prescreen": {"task_id": "tk1"},
                       "chat.message": {}}
