import hashlib
import hmac
import json
from datetime import UTC, datetime

from agora.core.config import get_settings
from agora.core.events import subscribe

GOT: list = []


@subscribe("chat.message")
def _cm(db, p):
    GOT.append(p)


@subscribe("feed.status")
def _fs(db, p):
    GOT.append(p)


def zpayload(token, **msg):
    m = {"id": 1, "sender_id": 5, "sender_email": "u@x", "type": "stream", "stream_id": 9, "subject": "t", "content": "hey", "timestamp": 1}
    m.update(msg)
    return {"token": token, "bot_email": "bot@z", "message": m}


def test_zulip_webhook(client, make_user, monkeypatch):
    GOT.clear()
    monkeypatch.setenv("AGORA_ZULIP_WEBHOOK_TOKEN", "tok")
    u = make_user(zulip_user_id="5")
    assert client.post("/v1/bridge/zulip/events", json=zpayload("wrong")).status_code == 401
    assert client.post("/v1/bridge/zulip/events", json=zpayload("tok")).json()["published"] is True
    ev = GOT[-1]
    assert ev["user_id"] == u.id and ev["channel_id"] == "9" and ev["text"] == "hey" and not ev["is_dm"]
    client.post("/v1/bridge/zulip/events", json=zpayload("tok", id=2, type="private", display_recipient=[{"id": 5}, {"id": 2}]))
    assert GOT[-1]["conversation_id"] == "dm:2,5" and GOT[-1]["is_dm"]
    assert client.post("/v1/bridge/zulip/events", json=zpayload("tok", id=3, sender_email="bot@z")).json()["published"] is False


def test_zulip_webhook_dev_fallback_to_internal_secret(client, monkeypatch):
    monkeypatch.delenv("AGORA_ZULIP_WEBHOOK_TOKEN", raising=False)
    assert client.post("/v1/bridge/zulip/events", json=zpayload(get_settings().internal_webhook_secret)).status_code == 200


def test_mastodon_webhook_dedicated_secret(client, monkeypatch):
    monkeypatch.setenv("AGORA_MASTODON_WEBHOOK_SECRET", "engine-secret")
    body = json.dumps({"event": "account.created", "object": {}}).encode()
    good = "sha256=" + hmac.new(b"engine-secret", body, hashlib.sha256).hexdigest()
    old = "sha256=" + hmac.new(get_settings().internal_webhook_secret.encode(), body, hashlib.sha256).hexdigest()
    assert client.post("/v1/bridge/mastodon/events", content=body, headers={"X-Hub-Signature": old}).status_code == 401
    assert client.post("/v1/bridge/mastodon/events", content=body, headers={"X-Hub-Signature": good}).status_code == 200


def test_mastodon_webhook(client, make_user):
    GOT.clear()
    u = make_user(mastodon_account_id="3")
    body = json.dumps({"event": "status.created", "created_at": datetime.now(UTC).isoformat(),
                       "object": {"id": "10", "content": "<p>yo</p>", "account": {"id": "3"},
                                  "visibility": "public", "url": "u"}}).encode()
    sig = "sha256=" + hmac.new(get_settings().internal_webhook_secret.encode(), body, hashlib.sha256).hexdigest()
    assert client.post("/v1/bridge/mastodon/events", content=body, headers={"X-Hub-Signature": "sha256=bad"}).status_code == 401
    r = client.post("/v1/bridge/mastodon/events", content=body, headers={"X-Hub-Signature": sig})
    assert r.json()["published"] is True
    assert GOT[-1]["user_id"] == u.id and GOT[-1]["text"] == "yo" and GOT[-1]["status_id"] == "10"
    body2 = json.dumps({"event": "account.created", "object": {}}).encode()
    sig2 = "sha256=" + hmac.new(get_settings().internal_webhook_secret.encode(), body2, hashlib.sha256).hexdigest()
    assert client.post("/v1/bridge/mastodon/events", content=body2, headers={"X-Hub-Signature": sig2}).json()["published"] is False
