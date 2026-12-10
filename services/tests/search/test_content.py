import logging

from agora.core import bridge, groups
from agora.modules.feed.models import FeedPost
from agora.modules.integrations.models import IntegrationWork
from agora.modules.moderation import service as mod_service
from tests.conftest import auth


def _search(client, user, q, kind):
    r = client.get("/v1/search", params={"q": q, "type": kind}, headers=auth(user))
    assert r.status_code == 200, r.text
    return r.json()


def test_posts_public_or_own_and_not_blocked(client, db, make_user, social):
    me, ann, bad = make_user("Me"), make_user("Ann"), make_user("Bad")
    pub = social.post_status(ann.mastodon_account_id, "New dataset on kelp forests")
    social.post_status(ann.mastodon_account_id, "kelp private note", visibility="private")
    own = social.post_status(me.mastodon_account_id, "my kelp draft", visibility="private")
    social.post_status(bad.mastodon_account_id, "kelp spam")
    mod_service.block(db, me.id, bad.id)
    db.commit()
    body = _search(client, me, "kelp", "posts")
    assert {r["id"] for r in body["results"]} == {pub, own}
    hit = next(r for r in body["results"] if r["id"] == pub)
    assert hit["title"] == "Post by Ann" and hit["url"] == f"/home?status={pub}"


def test_posts_fall_back_to_feed_index(client, db, make_user, monkeypatch):
    me, ann = make_user("Me"), make_user("Ann")
    monkeypatch.delattr(bridge.FakeSocialBridge, "search_statuses")
    db.add(FeedPost(status_id="s1", account_id=ann.mastodon_account_id, user_id=ann.id, text="Kelp grows fast"))
    db.add(FeedPost(status_id="s2", account_id=ann.mastodon_account_id, user_id=ann.id, text="kelp dm", visibility="direct"))
    db.commit()
    assert [r["id"] for r in _search(client, me, "kelp", "posts")["results"]] == ["s1"]


def test_posts_index_matches_every_word_not_only_the_exact_phrase(client, db, make_user, monkeypatch):
    me, ann = make_user("Me"), make_user("Ann")
    monkeypatch.delattr(bridge.FakeSocialBridge, "search_statuses")
    db.add(FeedPost(status_id="s1", account_id=ann.mastodon_account_id, user_id=ann.id,
                    text="Drought shifts mycorrhizal hubs, field note 7"))
    db.add(FeedPost(status_id="s2", account_id=ann.mastodon_account_id, user_id=ann.id, text="Mycorrhizal hubs in wet years"))
    db.add(FeedPost(status_id="s3", account_id=ann.mastodon_account_id, user_id=ann.id, text="Drought, hubs, mycorrhizal: hidden",
                    visibility="private"))
    db.commit()
    assert [r["id"] for r in _search(client, me, "mycorrhizal drought", "posts")["results"]] == ["s1"]
    hits = _search(client, me, "mycorrhizal hubs", "posts")["results"]
    assert {r["id"] for r in hits} == {"s1", "s2"}
    assert _search(client, me, "100%_drought", "posts")["results"] == []  # wildcards stay literal


def test_papers_deduped_and_anonymous(client, db, make_user):
    me, ann, bob, bad = make_user("Me"), make_user("Ann"), make_user("Bob"), make_user("Bad")
    for u in (ann, bob, me):
        db.add(IntegrationWork(user_id=u.id, source="openalex", external_id=f"W1-{u.id}", doi="10.1/kelp",
                               title="Kelp forest dynamics", abstract="We model kelp.", year=2024))
    db.add(IntegrationWork(user_id=bad.id, source="openalex", external_id="W9", doi="10.9/x", title="Kelp by a blocked one"))
    mod_service.block(db, bad.id, me.id)
    db.commit()
    body = _search(client, me, "kelp", "papers")
    assert len(body["results"]) == 1
    p = body["results"][0]
    assert p["id"] == "10.1/kelp" and p["url"] == "https://doi.org/10.1/kelp" and p["mine"] is True
    assert p["snippet"].startswith("2024 · ") and ann.id not in str(p) and bob.id not in str(p)


def test_messages_only_my_own_chats(client, db, make_user, chat):
    me, ann, bad = make_user("Me"), make_user("Ann"), make_user("Bad")
    g = groups.create_group(db, "Kelp lab", me.id, [ann.id, bad.id])
    other = groups.create_group(db, "Not mine", ann.id)
    db.commit()
    chat.send_as_user(ann.zulip_user_id, g.zulip_channel_id, "kelp samples arrive Monday", topic="general")
    chat.send_as_user(bad.zulip_user_id, g.zulip_channel_id, "kelp from blocked", topic="general")
    chat.send_as_user(ann.zulip_user_id, other.zulip_channel_id, "kelp secret elsewhere", topic="general")
    mod_service.block(db, me.id, bad.id)
    db.commit()
    body = _search(client, me, "kelp", "messages")
    assert [r["snippet"] for r in body["results"]] == ["kelp samples arrive Monday"]
    assert body["results"][0]["url"] == f"/chats/{g.id}" and body["results"][0]["title"] == "Kelp lab · Ann"


def test_messages_unavailable_without_bridge_search(client, make_user, monkeypatch):
    me = make_user("Me")
    monkeypatch.delattr(bridge.FakeChatBridge, "search_messages")
    body = _search(client, me, "kelp", "messages")
    assert body["results"] == [] and "messages" in body["unavailable"]


def test_all_types_short_query_and_logs(client, db, make_user, social, caplog):
    me, ann = make_user("Me"), make_user("Kelpie Ann")
    social.post_status(ann.mastodon_account_id, "kelp post")
    groups.create_group(db, "Kelp lab", me.id)
    db.commit()
    with caplog.at_level(logging.INFO, logger="agora"):
        body = _search(client, me, "kelp", "all")
    assert {r["type"] for r in body["results"]} == {"people", "groups", "posts"}
    assert set(body["counts"]) == {"people", "groups", "posts", "papers", "messages"}
    assert all("kelp" not in rec.getMessage().lower() for rec in caplog.records)
    assert _search(client, me, "k", "all")["results"] == []


def test_auth_rules(client, make_user):
    me = make_user("Me")
    agent = make_user("Bot", is_agent=True, owner_user_id=me.id)
    unchecked = make_user("New", adult_confirmed=False)
    assert client.get("/v1/search", params={"q": "kelp"}, headers=auth(agent)).status_code == 403
    assert client.get("/v1/search", params={"q": "kelp"}, headers=auth(unchecked)).status_code == 403
    assert client.get("/v1/search", params={"q": "kelp", "type": "bogus"}, headers=auth(me)).status_code == 422
    assert client.get("/v1/search", params={"q": "kelp"}).status_code == 401
