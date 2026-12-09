"""Mastodon webhook replay protection (Kimi audit M4): fresh signed timestamp, each signed body accepted once."""
import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta

from agora.core.config import get_settings
from agora.core.events import subscribe
from agora.modules.bridge.models import WebhookDelivery

SEEN: list = []


@subscribe("feed.status")
def _seen(db, p):
    SEEN.append(p["status_id"])


def _post(client, created_at, status_id="77", edited_at=None):
    payload = {"event": "status.updated" if edited_at else "status.created", "object": {
        "id": status_id, "content": "<p>hi</p>", "account": {"id": "9"}, "visibility": "public", "url": "u",
        "edited_at": edited_at}}
    if created_at is not None:
        payload["created_at"] = created_at
    body = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(get_settings().internal_webhook_secret.encode(), body, hashlib.sha256).hexdigest()
    return client.post("/v1/bridge/mastodon/events", content=body, headers={"X-Hub-Signature": sig})


def test_exact_replay_is_acknowledged_but_not_republished(client, db):
    SEEN.clear()
    now = datetime.now(UTC).isoformat()
    first = _post(client, now)
    assert first.status_code == 200 and first.json()["published"] is True
    again = _post(client, now)
    assert again.status_code == 200 and again.json() == {"ok": True, "published": False, "duplicate": True}
    assert SEEN == ["77"]
    assert db.query(WebhookDelivery).count() == 1


def test_an_edit_of_the_same_status_is_a_new_delivery(client):
    SEEN.clear()
    now = datetime.now(UTC)
    assert _post(client, now.isoformat()).json()["published"] is True
    later = (now + timedelta(seconds=30)).isoformat()
    assert _post(client, later, edited_at=later).json()["published"] is True
    assert SEEN == ["77", "77"]


def test_old_future_and_missing_timestamps_are_refused(client):
    SEEN.clear()
    now = datetime.now(UTC)
    assert _post(client, (now - timedelta(hours=2)).isoformat()).status_code == 400
    assert _post(client, (now + timedelta(hours=1)).isoformat()).status_code == 400
    assert _post(client, None).status_code == 400
    assert _post(client, "not a date").status_code == 400
    assert _post(client, "2026-12-07T10:00:00").status_code == 400  # no zone: refused
    assert SEEN == []


def test_failed_processing_can_be_retried(client, monkeypatch):
    """The delivery row commits with the published event: a failure rolls both back, so the engine's retry works."""
    from agora.modules.bridge import router as bridge_router

    SEEN.clear()
    now = datetime.now(UTC).isoformat()
    calls = {"n": 0}
    real = bridge_router.events.publish

    def flaky(db, kind, payload):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("downstream down")
        return real(db, kind, payload)

    monkeypatch.setattr(bridge_router.events, "publish", flaky)
    try:
        _post(client, now)
    except RuntimeError:
        pass  # the test client re-raises server errors
    assert _post(client, now).json()["published"] is True
    assert SEEN == ["77"]
