"""Feed engine -> Agora: per-member notification polling, and the real client's notification parsing."""
from datetime import UTC, datetime

import httpx

from agora.core.bridge import FakeSocialBridge, set_bridges
from agora.modules.bridge import feed_poll
from agora.modules.bridge.mastodon_client import MastodonBridge
from agora.modules.bridge.models import MastodonToken
from agora.modules.bridge.token_store import InMemoryTokenStore
from agora.modules.notifications.models import NotificationItem

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


class PollingSocial(FakeSocialBridge):
    def __init__(self):
        super().__init__()
        self.inbox: dict[str, list[dict]] = {}
        self.asked: list = []

    def notifications(self, account_id, since_id=None, types=("follow", "mention"), limit=30):
        self.asked.append((account_id, since_id, tuple(types)))
        items = [n for n in self.inbox.get(account_id, []) if since_id is None or int(n["id"]) > int(since_id)]
        return sorted(items, key=lambda n: -int(n["id"]))


def note(i, typ, actor, at="2026-12-06T11:00:00.000Z", text=""):
    return {"id": str(i), "type": typ, "created_at": at, "account_id": actor, "acct": f"u{actor}", "status_id": "s1" if text else None,
            "text": text, "url": "https://feed/s1" if text else ""}


def test_follow_and_mention_become_agora_notifications(db, make_user):
    ann, bob = make_user("Ann", mastodon_account_id="101"), make_user("Bob", mastodon_account_id="102")
    make_user("Unlinked", mastodon_account_id="103")
    db.add(MastodonToken(account_id="101", token="t"))
    db.commit()
    soc = PollingSocial()
    set_bridges(social=soc)
    soc.inbox["101"] = [note(5, "follow", "102", at="2026-11-01T00:00:00Z"),  # older than the first-poll window
                        note(6, "follow", "102"), note(7, "mention", "102", text="@ann see this")]
    assert feed_poll.poll_feed_notifications(db, now=NOW) == 2
    assert [a for a, *_ in soc.asked] == ["101"]  # only members whose token Agora holds
    items = {i.kind: i for i in db.query(NotificationItem).filter_by(user_id=ann.id)}
    assert set(items) == {"feed.follow", "feed.mention"}
    assert items["feed.mention"].body == "@ann see this" and items["feed.mention"].data["status_id"] == "s1"
    assert items["feed.follow"].title == "New follower"
    soc.inbox["101"].append(note(8, "mention", "102", at="2026-01-01T00:00:00Z", text="later"))
    assert feed_poll.poll_feed_notifications(db, now=NOW) == 1  # after the first poll, the cursor decides
    assert soc.asked[-1][1] == "7"
    assert feed_poll.poll_feed_notifications(db, now=NOW) == 0
    assert bob.id  # actor mapped (from_user_id) is used for block checks


def test_blocked_actor_is_not_notified(db, make_user, monkeypatch):
    ann, _bob = make_user("Ann", mastodon_account_id="101"), make_user("Bob", mastodon_account_id="102")
    db.add(MastodonToken(account_id="101", token="t"))
    db.commit()
    from agora.modules.moderation import api as moderation

    monkeypatch.setattr(moderation, "is_blocked", lambda db_, a, b: True)
    soc = PollingSocial()
    set_bridges(social=soc)
    soc.inbox["101"] = [note(6, "follow", "102")]
    assert feed_poll.poll_feed_notifications(db, now=NOW) == 1  # published, but the notifications module drops it
    assert db.query(NotificationItem).filter_by(user_id=ann.id).count() == 0


def test_fake_bridge_is_skipped(db):
    assert feed_poll.poll_feed_notifications(db, now=NOW) == 0


def test_real_client_notifications_uses_member_token():
    seen = []

    def h(req):
        seen.append(req)
        return httpx.Response(200, json=[
            {"id": "9", "type": "mention", "created_at": "2026-12-06T11:00:00.000Z", "account": {"id": "2", "acct": "bob"},
             "status": {"id": "77", "content": "<p>hi <span>@ann</span></p>", "url": "https://f/77"}},
            {"id": "8", "type": "follow", "created_at": "2026-12-06T10:00:00.000Z", "account": {"id": "3", "acct": "cy"}}])

    store = InMemoryTokenStore()
    store.set("1", "member-token")
    mb = MastodonBridge("https://f.test", "admin", store, transport=httpx.MockTransport(h))
    out = mb.notifications("1", since_id="5")
    assert seen[0].headers["authorization"] == "Bearer member-token"
    q = seen[0].url.params
    assert q.get_list("types[]") == ["follow", "mention"] and q["since_id"] == "5"
    assert out[0] == {"id": "9", "type": "mention", "created_at": "2026-12-06T11:00:00.000Z", "account_id": "2", "acct": "bob",
                      "status_id": "77", "text": "hi @ann", "url": "https://f/77"}
    assert out[1]["status_id"] is None and out[1]["text"] == ""


def test_real_client_delete_status_prefers_author_token():
    seen = []

    def h(req):
        seen.append(req)
        return httpx.Response(200, json={})

    store = InMemoryTokenStore()
    store.set("1", "member-token")
    mb = MastodonBridge("https://f.test", "admin", store, transport=httpx.MockTransport(h))
    mb.delete_status("77", account_id="1")
    mb.delete_status("78", account_id="unlinked")
    assert [r.headers["authorization"] for r in seen] == ["Bearer member-token", "Bearer admin"]


def test_likes_and_reposts_notify_the_author_without_text(db, make_user):
    ann, _bob = make_user("Ann", mastodon_account_id="101"), make_user("Bob", mastodon_account_id="102")
    db.add(MastodonToken(account_id="101", token="t"))
    db.commit()
    soc = PollingSocial()
    set_bridges(social=soc)
    soc.inbox["101"] = [note(9, "favourite", "102", text="my private draft words"), note(10, "reblog", "102", text="x")]
    assert feed_poll.poll_feed_notifications(db, now=NOW) == 2
    assert set(soc.asked[-1][2]) >= {"favourite", "reblog"}
    items = {i.kind: i for i in db.query(NotificationItem).filter_by(user_id=ann.id)}
    assert items["feed.favourite"].title == "Someone liked your post" and items["feed.favourite"].body == ""
    assert items["feed.reblog"].title == "Someone reposted your post"
