"""Chat call button (third-pass audit N7): the chat engine's call links point at Agora's own `/meet/chat/<id>` page,
and the meet module signs a short-lived join link for Agora's Jitsi for any signed-in, age-checked human member.
Before the fix the kind `chat` did not exist (404), so the engine fell back to the public meet.jit.si."""
from __future__ import annotations

import jwt
import pytest

from agora.core import meetings
from agora.core.auth import AGE_CHECK_DETAIL
from agora.core.config import get_settings
from agora.core.models import User
from tests.conftest import auth

CALL_ID = "123456789012345"  # the engine's call button uses a random 15-digit id


@pytest.fixture
def signing(monkeypatch):
    monkeypatch.setenv("AGORA_JITSI_APP_ID", "agora")
    monkeypatch.setenv("AGORA_JITSI_APP_SECRET", "s3cret")
    monkeypatch.delenv("AGORA_JITSI_XMPP_DOMAIN", raising=False)


def _member(db, make_user, name: str) -> User:
    return make_user(name, age_checked=True)  # make_user commits: the API's own session sees it (also on Postgres)


def test_chat_call_link_signed_for_member(client, db, make_user, signing):
    a, b = _member(db, make_user, "A"), _member(db, make_user, "B")
    ra = client.get(f"/v1/meet/chat/{CALL_ID}", headers=auth(a))
    rb = client.get(f"/v1/meet/chat/{CALL_ID}", headers=auth(b))
    assert ra.status_code == 200 and rb.status_code == 200
    assert ra.headers["cache-control"] == "no-store"
    ja, jb = ra.json(), rb.json()
    # Same call id -> same room for both members; it is Agora's Jitsi, signed, never the public service.
    assert ja["room"] == jb["room"] == meetings.room_for_ref("chat", CALL_ID, prefix="chat")
    # Agora's Jitsi (AGORA_JITSI_BASE_URL; compose sets https://meet.<DOMAIN>), signed, not a bare room link.
    assert ja["signed"] and ja["url"].startswith(get_settings().jitsi_base_url.rstrip("/") + "/chat-")
    assert ja["moderator"] is False
    claims = jwt.decode(ja["url"].split("?jwt=", 1)[1], "s3cret", algorithms=["HS256"], audience="jitsi")
    assert claims["room"] == ja["room"] and claims["moderator"] is False
    # The room is not the bare call id (the id is visible in chat; the room needs the server key).
    assert CALL_ID not in ja["room"]


def test_chat_call_room_differs_from_other_kinds(signing):
    assert meetings.room_for_ref("chat", CALL_ID, prefix="chat") != meetings.room_for_ref("interview", CALL_ID)


@pytest.mark.parametrize("ref", ["abc", "12345", "1" * 21, "12345678901234x", "../123456789"])
def test_chat_call_rejects_malformed_ids(client, db, make_user, signing, ref):
    a = _member(db, make_user, "A")
    assert client.get(f"/v1/meet/chat/{ref}", headers=auth(a)).status_code == 404


def test_chat_call_needs_age_checked_active_member(client, db, make_user, signing):
    u = make_user("NoAgeCheck", age_checked=False, adult_confirmed=False)
    # Refused by the central age gate in core/auth.py get_principal (identity lane) before the route runs: 403 with
    # the age-check detail (integration: this lane asserted its own 404 from chat_calls.resolve, which still backs it).
    r = client.get(f"/v1/meet/chat/{CALL_ID}", headers=auth(u))
    assert r.status_code == 403 and r.json()["detail"] == AGE_CHECK_DETAIL
    s = make_user("Suspended", age_checked=True, status="suspended")
    assert client.get(f"/v1/meet/chat/{CALL_ID}", headers=auth(s)).status_code == 404


def test_chat_call_needs_sign_in(client, signing):
    assert client.get(f"/v1/meet/chat/{CALL_ID}").status_code == 401
