"""Third-pass N8: an adult stranger cannot follow a 13-17 year old on the feed, and a feed follow that fails the teen
rule never counts as a follower for followers-only profile fields. Ported from the audit PoC
(third-pass/poc/B/test_follow.py), which showed the follow succeeding and the field leaking."""
from __future__ import annotations

from tests.conftest import auth
from tests.moderation.teen_helpers import chosen_group


def _kid_with_followers_only_topics(client, make_user):
    kid = make_user("Kid", age_checked=True, adult_confirmed=False)
    r = client.patch("/v1/profile/me", json={"topics": ["my school project"], "visibility": {"topics": "followers"}},
                     headers=auth(kid))
    assert r.status_code == 200, r.text
    return kid


def test_adult_stranger_cannot_follow_a_minor(client, db, make_user, social):
    adult = make_user("Adult", age_checked=True)
    kid = _kid_with_followers_only_topics(client, make_user)
    r = client.post(f"/v1/feed/follow/{kid.id}", headers=auth(adult))
    assert r.status_code == 403  # before the fix: 200
    assert not social.called("follow")
    assert "topics" not in client.get(f"/v1/profile/{kid.id}", headers=auth(adult)).json()


def test_follow_allowed_when_the_teen_rule_allows_it(client, db, make_user, social):
    adult = make_user("Teacher", age_checked=True)
    kid = _kid_with_followers_only_topics(client, make_user)
    teen = make_user("Peer", age_checked=True, adult_confirmed=False)
    assert client.post(f"/v1/feed/follow/{kid.id}", headers=auth(teen)).status_code == 200  # two younger members
    # A shared group counts only when the younger member chose it (third-pass N2, moderation/teen.py; merged with this
    # lane at integration): a third person's group the teen joined by their own request, the adult already there.
    chosen_group(db, make_user, adult, kid)
    assert client.post(f"/v1/feed/follow/{kid.id}", headers=auth(adult)).status_code == 200  # shared group
    assert client.get(f"/v1/profile/{kid.id}", headers=auth(adult)).json()["topics"] == ["my school project"]


def test_engine_side_follow_by_a_stranger_does_not_count_as_follower(client, db, make_user, social):
    """A follow made in the engine's own UI (not through Agora) must not open followers-only fields."""
    adult = make_user("Adult", age_checked=True)
    kid = _kid_with_followers_only_topics(client, make_user)
    social.follow(adult.mastodon_account_id, kid.mastodon_account_id)
    assert "topics" not in client.get(f"/v1/profile/{kid.id}", headers=auth(adult)).json()


def test_unfollow_is_always_allowed(client, db, make_user, social):
    adult = make_user("Adult", age_checked=True)
    kid = _kid_with_followers_only_topics(client, make_user)
    social.follow(adult.mastodon_account_id, kid.mastodon_account_id)
    assert client.delete(f"/v1/feed/follow/{kid.id}", headers=auth(adult)).status_code == 200
    assert kid.mastodon_account_id not in social.following(adult.mastodon_account_id)


def test_adults_follow_each_other_as_before(client, db, make_user, social):
    a, b = make_user("A", age_checked=True), make_user("B", age_checked=True)
    assert client.post(f"/v1/feed/follow/{b.id}", headers=auth(a)).status_code == 200
    assert b.mastodon_account_id in social.following(a.mastodon_account_id)
