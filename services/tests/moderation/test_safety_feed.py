"""Mutes and muted words apply to Agora's own feed endpoints, for the viewer only."""
from agora.modules.moderation import api
from tests.conftest import auth


def test_feed_hides_muted_people_and_words_for_viewer_only(client, db, social, make_user):
    me, a, b, other = make_user("Me"), make_user("Ann"), make_user("Bob"), make_user("Other")
    social.post_status(a.mastodon_account_id, "Big SPOILERS for the finale")
    social.post_status(a.mastodon_account_id, "ann on polymers")
    social.post_status(b.mastodon_account_id, "bob post")
    for viewer in (me, other):
        social.follow(viewer.mastodon_account_id, a.mastodon_account_id)
        social.follow(viewer.mastodon_account_id, b.mastodon_account_id)
    client.post(f"/v1/moderation/mutes/{b.id}", headers=auth(me))
    client.post("/v1/moderation/muted-words", json={"phrase": "spoilers", "duration": "7d"}, headers=auth(me))
    texts = [i["text"] for i in client.get("/v1/feed/home", headers=auth(me)).json()["items"]]
    assert texts == ["ann on polymers"]
    assert len(client.get("/v1/feed/home", headers=auth(other)).json()["items"]) == 3  # nobody else is affected


def test_is_minor_uses_account_flags(db, make_user):
    assert not api.is_minor(db, make_user().id)
    assert api.is_minor(db, make_user(age_checked=True, adult_confirmed=False).id)
    assert not api.is_minor(db, make_user(age_checked=False, adult_confirmed=False).id)  # not checked yet: not a member
