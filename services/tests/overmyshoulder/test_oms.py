from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi import HTTPException

from agora.core.ids import utcnow
from agora.modules.notifications.models import NotificationItem
from agora.modules.overmyshoulder import api, dispatch, jitsi, service
from agora.modules.overmyshoulder.models import Helper, HelpRequest
from tests.conftest import auth


def _helper(db, user, instruments=("confocal",), langs=("en",), tz="UTC", windows=(), on_call=True):
    h = service.upsert_helper(db, user.id, "", list(instruments), list(langs), tz, list(windows))
    if on_call:
        service.set_on_call(db, user.id, 60)
    return h


def test_normalise_and_match():
    assert dispatch.tags_from("Confocal microscope, Zeiss LSM 880") == ["confocal", "zeiss-lsm-880"]
    assert dispatch.normalise("FACS") == "flow-cytometry"
    assert dispatch.match_strength(["zeiss-lsm-880"], ["zeiss-lsm-980", "confocal"]) > 0
    assert dispatch.match_strength(["hplc"], ["confocal"]) == 0


def test_windows_are_local_time_and_dst_safe():
    w = [{"days": list(range(7)), "start": "09:00", "end": "17:00"}]
    # 10:00 in New York: EST (UTC-5) in January, EDT (UTC-4) in July
    assert dispatch.in_window(w, "America/New_York", datetime(2026, 1, 15, 15, 0, tzinfo=UTC))
    assert dispatch.in_window(w, "America/New_York", datetime(2026, 7, 15, 14, 0, tzinfo=UTC))
    assert not dispatch.in_window(w, "America/New_York", datetime(2026, 7, 15, 12, 30, tzinfo=UTC))  # 08:30 EDT
    night = [{"days": [4], "start": "22:00", "end": "02:00"}]  # Friday night into Saturday
    assert dispatch.in_window(night, "UTC", datetime(2026, 12, 5, 1, 0, tzinfo=UTC))  # Saturday 01:00
    assert not dispatch.in_window(night, "UTC", datetime(2026, 12, 6, 1, 0, tzinfo=UTC))  # Sunday 01:00


def test_dispatch_waves_accept_and_session(db, make_user, monkeypatch):
    req_user = make_user("Req")
    helpers = [make_user(f"H{i}") for i in range(5)]
    for h in helpers:
        _helper(db, h)
    _helper(db, make_user("French"), langs=("fr",))
    _helper(db, make_user("Asleep"), on_call=False, windows=[{"days": [], "start": "09:00", "end": "10:00"}])
    st = api.request_help(db, req_user.id, "Confocal microscope", "Image goes black at 63x", "high", ["en"])
    assert st["state"] == "dispatching" and st["wave"] == 1
    db.flush()  # event_log keeps no notification data (by design): read the delivered items
    pings = [{"data": n.data or {}} for n in db.query(NotificationItem).all() if n.kind == "overmyshoulder.ping"]
    assert len(pings) == 3 and all(p["data"]["priority"] == "high" for p in pings)
    req = db.get(HelpRequest, st["id"])
    service.advance(db, req, utcnow() + timedelta(minutes=3))
    assert req.wave == 2
    first = next(p for p in req_pings(db, req) if p.status == "pinged")
    service.accept(db, req.id, first.helper_id)
    assert req.state == "matched"
    other = next(p for p in req_pings(db, req) if p.status == "closed")
    with pytest.raises(HTTPException):
        service.accept(db, req.id, other.helper_id)
    s = service.session_for(db, req.id, req_user.id)
    assert s["url"].startswith("https://meet.jit.si/oms-") and s["jwt"] is None and s["camera_hint"] == "rear"
    assert s["recording_allowed"] is False and "patient" in s["notices"]["privacy"]
    with pytest.raises(HTTPException):
        service.session_for(db, req.id, helpers[4].id if helpers[4].id != first.helper_id else helpers[3].id)


def req_pings(db, req):
    from agora.modules.overmyshoulder.models import Ping

    return db.query(Ping).filter(Ping.request_id == req.id).all()


def test_jwt_minting(monkeypatch):
    monkeypatch.setenv("AGORA_JITSI_APP_ID", "agora")
    monkeypatch.setenv("AGORA_JITSI_APP_SECRET", "s3cret")
    room = jitsi.new_room_name()
    assert len(room) > 20 and room != jitsi.new_room_name()
    r = jitsi.room_for(room, "u1", "Ann", moderator=True, recording=False)
    claims = jwt.decode(r["jwt"], "s3cret", algorithms=["HS256"], audience="jitsi")
    assert claims["room"] == room and claims["iss"] == "agora" and claims["sub"] == "meet.jitsi"  # compose XMPP_DOMAIN
    assert claims["context"]["user"]["id"] != "u1" and "email" not in claims["context"]["user"]
    assert claims["context"]["features"]["recording"] is False and claims["moderator"] is True
    assert 0 < claims["exp"] - claims["iat"] <= 90 * 60
    assert f"?jwt={r['jwt']}" in r["url"]


def test_recording_needs_both_consents_rating_assist_and_no_show(db, make_user, monkeypatch):
    r, h1, h2 = make_user("R"), make_user("H1"), make_user("H2")
    _helper(db, h1, instruments=("qpcr",))
    st = api.request_help(db, r.id, "qPCR", "Ct values all over the place")
    service.accept(db, st["id"], h1.id)
    # h1 never joined: no-show, next wave goes to h2
    _helper(db, h2, instruments=("rt-qpcr",))
    service.no_show(db, st["id"], r.id)
    assert db.query(Helper).filter_by(user_id=h1.id).one().no_show_count == 1
    req = db.get(HelpRequest, st["id"])
    assert req.state == "dispatching"
    service.accept(db, req.id, h2.id)
    service.set_recording_consent(db, req.id, r.id, True)
    assert not service.recording_allowed(req)
    service.set_recording_consent(db, req.id, h2.id, True)
    assert service.recording_allowed(req)
    with pytest.raises(HTTPException):
        service.rate(db, req.id, r.id, 5)
    service.complete(db, req.id, h2.id)
    res = service.rate(db, req.id, r.id, 5, "great", give_assist=True)  # real assists module
    assert res["rated"] and res["assist_id"]
    assert service.rate(db, req.id, h2.id, 4)["assist_id"] is None
    with pytest.raises(HTTPException):
        service.rate(db, req.id, r.id, 5)
    assert api.helper_view(db.query(Helper).filter_by(user_id=h2.id).one())["rating"] == 5


def test_nobody_awake_fallbacks(db, make_user):
    r = make_user("R")
    st = api.request_help(db, r.id, "HPLC", "Pressure spikes")
    assert st["state"] == "unanswered"
    fb = service.fallbacks(db, st["id"], r.id)
    assert fb["secondopinion"]["payload"]["context_kind"] == "overmyshoulder"
    assert fb["missingpiece"]["payload"]["skills"] == ["hplc"]
    esc = service.to_secondopinion(db, st["id"], r.id)
    assert esc["context_id"] == st["id"]
    with pytest.raises(HTTPException):
        service.fallbacks(db, st["id"], make_user("X").id)


def test_blocked_helpers_skipped(db, make_user, monkeypatch):
    r, h = make_user("R"), make_user("H")
    _helper(db, h)
    from agora.modules.moderation import api as mod

    monkeypatch.setattr(mod, "blocked_ids", lambda db, uid: {h.id})
    assert api.request_help(db, r.id, "confocal", "x")["state"] == "unanswered"


def test_routes_and_privacy(client, db, make_user):
    r, h, eve = make_user("R"), make_user("H"), make_user("Eve")
    db.commit()
    resp = client.put("/v1/overmyshoulder/helper", headers=auth(h), json={
        "skills_text": "Zeiss LSM 880, confocal", "languages": ["en"], "timezone": "Europe/Berlin",
        "windows": [{"days": [0, 1, 2, 3, 4], "start": "08:00", "end": "18:00"}]})
    assert resp.status_code == 200 and "zeiss-lsm-880" in resp.json()["instruments"]
    assert client.put("/v1/overmyshoulder/helper", headers=auth(h), json={"timezone": "Mars/Base"}).status_code == 400
    assert client.post("/v1/overmyshoulder/helper/on-call", headers=auth(h), json={"minutes": 30}).json()["on_call_until"]
    resp = client.post("/v1/overmyshoulder/requests", headers=auth(r), json={"instrument": "confocal", "problem": "No signal"})
    rid = resp.json()["id"]
    assert client.get(f"/v1/overmyshoulder/requests/{rid}", headers=auth(eve)).status_code == 404
    assert client.get("/v1/overmyshoulder/pings", headers=auth(h)).json()[0]["id"] == rid
    assert client.post(f"/v1/overmyshoulder/requests/{rid}/accept", headers=auth(eve)).status_code == 404
    acc = client.post(f"/v1/overmyshoulder/requests/{rid}/accept", headers=auth(h)).json()
    assert acc["session"]["role"] == "helper"
    assert client.get(f"/v1/overmyshoulder/requests/{rid}/session", headers=auth(eve)).status_code == 404
    assert client.get(f"/v1/overmyshoulder/requests/{rid}/session", headers=auth(r)).json()["role"] == "requester"
    assert client.post(f"/v1/overmyshoulder/requests/{rid}/complete", headers=auth(r)).json()["state"] == "completed"
    assert client.post(f"/v1/overmyshoulder/requests/{rid}/rate", headers=auth(r), json={"stars": 5}).status_code == 200
    exp = api.export_user_data(db, h.id)
    assert exp["helper_profile"]["instruments"] and exp["pings"]
    from agora.core import events

    events.publish(db, "user.deleted", {"user_id": h.id})
    assert db.query(Helper).count() == 0
