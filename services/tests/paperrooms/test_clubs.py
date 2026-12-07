from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi import HTTPException

from agora.core import groups
from agora.modules.paperrooms import clubs, resolver
from agora.modules.paperrooms.models import ClubSession
from agora.modules.paperrooms.scheduler import add_interval, in_waking_hours, pick_slot, schedule_due_sessions
from tests.conftest import auth

NY, TOKYO, LON = ZoneInfo("America/New_York"), ZoneInfo("Asia/Tokyo"), ZoneInfo("Europe/London")


def test_waking_hours_dst():
    # 2026-03-08 US spring forward: 13:00 UTC is 09:00 EDT (after change), 08:00 EST would be 13:00 UTC before
    assert in_waking_hours(datetime(2026, 3, 9, 12, 0, tzinfo=UTC), 60, NY, 8, 21)  # 08:00 EDT
    assert not in_waking_hours(datetime(2026, 3, 9, 11, 30, tzinfo=UTC), 60, NY, 8, 21)  # 07:30 EDT
    assert in_waking_hours(datetime(2026, 3, 6, 13, 0, tzinfo=UTC), 60, NY, 8, 21)  # 08:00 EST
    assert not in_waking_hours(datetime(2026, 3, 6, 12, 0, tzinfo=UTC), 60, NY, 8, 21)  # 07:00 EST
    assert not in_waking_hours(datetime(2026, 3, 9, 1, 30, tzinfo=UTC), 60, NY, 8, 21)


def test_add_interval():
    assert add_interval(datetime(2026, 1, 31, tzinfo=UTC), "monthly").date().isoformat() == "2026-02-28"
    assert add_interval(datetime(2026, 12, 5, tzinfo=UTC), "monthly").date().isoformat() == "2027-01-05"


def test_pick_slot_majority_and_rotation():
    zones = {"a": NY, "d": NY, "b": LON, "c": LON, "t": TOKYO}
    start = datetime(2026, 6, 1, 0, 0, tzinfo=UTC)
    _, fit, missed = pick_slot(zones, start, 3, 60, 8, 21, {})
    assert set(fit) == {"a", "d", "b", "c"} and missed == ["t"]  # NY + London overlap; Tokyo out
    # Tokyo repeatedly left out: its weight rises until a slot that includes it wins
    _, fit2, _ = pick_slot(zones, start, 3, 60, 8, 21, {"t": 9})
    assert "t" in fit2


def _setup(db, make_user, tzs):
    users = [make_user() for _ in tzs]
    g = groups.create_group(db, "Club", users[0].id, member_ids=[u.id for u in users[1:]])
    return users, g


def test_schedule_due_and_reminders(db, make_user, monkeypatch, chat):
    resolver.set_resolver(resolver.FakePaperResolver())
    users, g = _setup(db, make_user, ["America/New_York", "Europe/London"])
    zmap = {users[0].id: "America/New_York", users[1].id: "Europe/London"}
    monkeypatch.setattr("agora.modules.profile.api.get_profile", lambda db, uid: {"timezone": zmap[uid]}, raising=False)
    events = []
    monkeypatch.setattr("agora.modules.paperrooms.scheduler.notify", lambda db, uid, kind, *a, **k: events.append((uid, kind)))
    club = clubs.create_club(db, users[0].id, g.id, "Weekly club")
    p1 = clubs.queue_paper(db, club.id, users[0].id, "10.1234/a")
    p2 = clubs.queue_paper(db, club.id, users[1].id, "10.1234/b")
    clubs.vote(db, p2.id, users[0].id)
    clubs.vote(db, p2.id, users[1].id)
    clubs.vote(db, p2.id, users[1].id)  # idempotent
    now = datetime(2026, 6, 1, 6, 0, tzinfo=UTC)
    out = schedule_due_sessions(db, now)
    assert out["scheduled"] == 1
    s = db.query(ClubSession).one()
    assert s.paper_id == p2.id and s.jitsi_url.endswith(f"/meet/journalclub/{s.id}") and not s.missed_user_ids
    assert {e[0] for e in events} == {users[0].id, users[1].id}
    assert schedule_due_sessions(db, now)["scheduled"] == 0  # idempotent
    # scheduled less than 24h ahead: only the 1h reminder remains
    start = s.start_at.replace(tzinfo=UTC)
    assert schedule_due_sessions(db, start - timedelta(hours=3))["reminders"] == 0
    assert schedule_due_sessions(db, start - timedelta(minutes=30))["reminders"] == 2
    assert schedule_due_sessions(db, start - timedelta(minutes=20))["reminders"] == 0
    # after the session ends the next one is scheduled a week later
    later = s.end_at.replace(tzinfo=UTC) + timedelta(minutes=5)
    out = schedule_due_sessions(db, later)
    assert out["closed"] == 1 and out["scheduled"] == 1
    starts = sorted(x.start_at.replace(tzinfo=UTC) for x in db.query(ClubSession).all())
    assert timedelta(days=6) < starts[1] - starts[0] < timedelta(days=8)
    assert p1.status == "chosen" and p2.status == "done"


def test_club_routes_and_permissions(client, db, make_user):
    resolver.set_resolver(resolver.FakePaperResolver())
    a, b, out = make_user(), make_user(), make_user()
    g = groups.create_group(db, "Club", a.id, member_ids=[b.id])
    db.commit()
    r = client.post("/v1/paperrooms/clubs", json={"group_id": g.id, "name": "JC", "cadence": "monthly"}, headers=auth(a))
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    assert client.post("/v1/paperrooms/clubs", json={"group_id": g.id, "name": "JC"}, headers=auth(b)).status_code == 403
    assert client.post("/v1/paperrooms/clubs", json={"group_id": g.id, "name": "JC", "cadence": "daily"},
                       headers=auth(a)).status_code == 400
    assert client.get(f"/v1/paperrooms/clubs/{cid}", headers=auth(out)).status_code == 404
    pr = client.post(f"/v1/paperrooms/clubs/{cid}/papers", json={"identifier": "arxiv:2301.00001"}, headers=auth(b))
    assert pr.status_code == 200
    assert client.post(f"/v1/paperrooms/clubs/{cid}/papers", json={"identifier": "arxiv:2301.00001"}, headers=auth(b)).status_code == 409
    pid = pr.json()["id"]
    assert client.post(f"/v1/paperrooms/clubs/papers/{pid}/vote", headers=auth(out)).status_code == 404
    assert client.post(f"/v1/paperrooms/clubs/papers/{pid}/vote", headers=auth(a)).json()["votes"] == 1
    assert client.post(f"/v1/paperrooms/clubs/{cid}/schedule", headers=auth(b)).status_code == 403
    s = client.post(f"/v1/paperrooms/clubs/{cid}/schedule", headers=auth(a))
    assert s.status_code == 200 and s.json()["jitsi_url"]
    assert client.post("/v1/paperrooms/clubs/run-due", headers=auth(a)).status_code == 403
    assert client.post("/v1/paperrooms/clubs/run-due", headers=auth(a, "admin")).status_code == 200


def test_validation(db, make_user):
    u = make_user()
    g = groups.create_group(db, "G", u.id)
    with pytest.raises(HTTPException):
        clubs.create_club(db, u.id, g.id, "x", wake_start=20, wake_end=21, duration_min=120)


def test_journal_club_link_is_token_free_and_signed_per_member(client, db, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_JITSI_APP_SECRET", "test-secret")
    monkeypatch.setenv("AGORA_WEB_URL", "https://app.example")
    resolver.set_resolver(resolver.FakePaperResolver())
    a, b, out = make_user(), make_user(), make_user()
    g = groups.create_group(db, "Club", a.id, member_ids=[b.id])
    club = clubs.create_club(db, a.id, g.id, "JC")
    db.commit()
    r = client.post(f"/v1/paperrooms/clubs/{club.id}/schedule", headers=auth(a)).json()
    sid = r["session_id"]
    assert r["jitsi_url"] == f"https://app.example/meet/journalclub/{sid}"
    stored = db.get(ClubSession, sid).jitsi_url
    assert stored == r["jitsi_url"] and "jwt" not in stored
    view = client.get(f"/v1/paperrooms/clubs/{club.id}", headers=auth(b)).json()
    assert view["sessions"][0]["jitsi_url"] == r["jitsi_url"]
    ja = client.get(f"/v1/meet/journalclub/{sid}", headers=auth(a)).json()
    jb = client.get(f"/v1/meet/journalclub/{sid}", headers=auth(b)).json()
    assert ja["signed"] and ja["moderator"] and "jwt=" in ja["url"]
    assert jb["signed"] and not jb["moderator"] and jb["room"] == ja["room"]
    assert client.get(f"/v1/meet/journalclub/{sid}", headers=auth(out)).status_code == 404
    assert client.get("/v1/meet/journalclub/nope", headers=auth(a)).status_code == 404
