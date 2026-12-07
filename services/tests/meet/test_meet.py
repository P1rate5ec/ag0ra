"""Signed Jitsi links: one shared signer, links issued per viewer at view time, nothing signed stored or posted."""
from __future__ import annotations

import jwt
import pytest

from agora.core import groups, meetings
from tests.conftest import auth


@pytest.fixture
def signing(monkeypatch):
    monkeypatch.setenv("AGORA_JITSI_APP_ID", "agora")
    monkeypatch.setenv("AGORA_JITSI_APP_SECRET", "s3cret")
    monkeypatch.delenv("AGORA_JITSI_XMPP_DOMAIN", raising=False)
    monkeypatch.delenv("AGORA_JITSI_TOKEN_MINUTES", raising=False)


def _claims(url: str) -> dict:
    return jwt.decode(url.split("?jwt=", 1)[1], "s3cret", algorithms=["HS256"], audience="jitsi")


def test_signer_claims_match_compose(signing):
    room = meetings.new_room()
    assert room == room.lower() and len(room) >= 32 and room != meetings.new_room()
    j = meetings.join_url(room, "user-123", "Pen Name", moderator=False)
    c = _claims(j["url"])
    assert c["iss"] == "agora" and c["aud"] == "jitsi" and c["sub"] == "meet.jitsi" and c["room"] == room
    assert c["moderator"] is False and 0 < c["exp"] - c["iat"] <= 20 * 60
    user = c["context"]["user"]
    assert user["name"] == "Pen Name" and user["id"] != "user-123" and set(user) == {"id", "name", "moderator"}
    assert c["context"]["features"]["recording"] is False


def test_unsigned_without_secret(monkeypatch):
    monkeypatch.delenv("AGORA_JITSI_APP_SECRET", raising=False)
    j = meetings.join_url("agora-x", "u", "n", True)
    assert not j["signed"] and "jwt" not in j["url"]


def test_room_for_ref_is_stable_and_keyed(monkeypatch):
    monkeypatch.setenv("AGORA_JITSI_APP_SECRET", "k1")
    r1 = meetings.room_for_ref("interview", "abc")
    assert r1 == meetings.room_for_ref("interview", "abc") and r1 != meetings.room_for_ref("skillswap", "abc")
    monkeypatch.setenv("AGORA_JITSI_APP_SECRET", "k2")
    assert meetings.room_for_ref("interview", "abc") != r1  # not derivable from the id alone


def _connect(client, a, b) -> dict:
    r = client.post("/v1/requests", json={"to_user_id": b.id, "note": "hi"}, headers=auth(a))
    return client.post(f"/v1/requests/{r.json()['id']}/accept", headers=auth(b)).json()["interview"]


def test_interview_link_signed_per_viewer(client, make_user, signing, chat):
    a, b, c = make_user("A"), make_user("B"), make_user("C")
    iv = _connect(client, a, b)
    (args, _), = chat.called("open_dm")
    assert "jwt" not in args[1] and "jwt" not in iv["jitsi_url"]
    ra = client.get(f"/v1/meet/interview/{iv['id']}", headers=auth(a))
    assert ra.status_code == 200 and ra.headers["cache-control"] == "no-store"
    ja, jb = ra.json(), client.get(f"/v1/meet/interview/{iv['id']}", headers=auth(b)).json()
    assert ja["signed"] and ja["room"] == jb["room"] and ja["url"] != jb["url"]
    ca, cb = _claims(ja["url"]), _claims(jb["url"])
    assert ca["room"] == ja["room"] and ca["context"]["user"]["id"] != cb["context"]["user"]["id"]
    assert ca["context"]["user"]["name"] == "A" and ca["moderator"] is True
    # outsiders, unknown refs and unknown kinds get the same 404; agents cannot join at all
    for path in (f"/v1/meet/interview/{iv['id']}", "/v1/meet/interview/nope", f"/v1/meet/other/{iv['id']}"):
        r = client.get(path, headers=auth(c))
        assert r.status_code == 404 and r.json()["detail"] == "meeting not found"
    bot = make_user("Bot", is_agent=True)
    assert client.get(f"/v1/meet/interview/{iv['id']}", headers=auth(bot)).status_code == 403


def test_group_interview_newcomer_not_moderator(client, db, make_user, signing):
    from agora.modules.requests import service

    admin, member, newcomer = make_user("Ad"), make_user("Me"), make_user("New")
    g = groups.create_group(db, "Lab", admin.id, [member.id])
    iv = service.start_group_interview(db, g.id, newcomer.id, admin.id)
    db.commit()
    assert "jwt" not in iv.jitsi_url
    assert meetings.issue(db, "interview", iv.id, newcomer.id)["moderator"] is False
    assert meetings.issue(db, "interview", iv.id, member.id)["moderator"] is True


def test_oms_uses_shared_signer(signing):
    from agora.modules.overmyshoulder import jitsi

    r = jitsi.room_for(jitsi.new_room_name(), "u1", "Ann", moderator=True, recording=False)
    c = jwt.decode(r["jwt"], "s3cret", algorithms=["HS256"], audience="jitsi")
    assert c["sub"] == "meet.jitsi" and c["room"] == r["room"] and r["room"].startswith("oms-")
