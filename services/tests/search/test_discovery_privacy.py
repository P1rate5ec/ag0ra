"""Permission-aware search for groups and posts (plan Phase 2 item 6): private groups never surface to non-members,
the viewer's membership state is part of the contract, posts fail closed, younger authors are not findable by adult
strangers through their posts, and block lookups that fail make the source unavailable instead of leaking."""
from __future__ import annotations

from agora.core import groups
from agora.modules.groups import states
from agora.modules.moderation import api as mod_api
from tests.conftest import auth


def _search(client, user, q, kind):
    r = client.get("/v1/search", params={"q": q, "type": kind}, headers=auth(user))
    assert r.status_code == 200, r.text
    return r.json()


def test_private_group_never_found_by_non_member_whatever_the_query(client, db, make_user):
    me, other = make_user("Me"), make_user("Other")
    g = groups.create_group(db, "Quiet Kelp Lab", other.id, description="unpublished kelp genome")
    db.commit()
    for q in ("quiet kelp lab", "kelp", "genome", g.id[:8]):
        assert _search(client, me, q, "groups")["results"] == []


def test_public_group_carries_state_and_join_url(client, db, make_user):
    me, other = make_user("Me"), make_user("Other")
    g = groups.create_group(db, "Kelp Circle", other.id, meta={"visibility": "public"})
    db.commit()
    hit = _search(client, me, "kelp", "groups")["results"][0]
    assert hit["id"] == g.id and hit["state"] == "none" and hit["member"] is False
    assert hit["url"] == f"/join/{g.id}"  # the preview + ask-to-join page, not the members-only chat page
    client.post(f"/v1/groups/{g.id}/join-requests", json={}, headers=auth(me))
    assert _search(client, me, "kelp", "groups")["results"][0]["state"] == "pending"


def test_explicit_private_overrides_legacy_flag(client, db, make_user):
    me, other = make_user("Me"), make_user("Other")
    groups.create_group(db, "Kelp Old", other.id, meta={"discoverable": True, "visibility": "private"})
    db.commit()
    assert _search(client, me, "kelp", "groups")["results"] == []


def test_banned_viewer_does_not_get_the_group(client, db, make_user):
    me, other = make_user("Me"), make_user("Other")
    g = groups.create_group(db, "Kelp Circle", other.id, meta={"visibility": "public"})
    states.ban(db, g, other.id, me.id)
    db.commit()
    assert _search(client, me, "kelp", "groups")["results"] == []


def test_post_without_explicit_public_visibility_is_hidden(client, db, make_user, social):
    me, ann = make_user("Me"), make_user("Ann")
    sid = social.post_status(ann.mastodon_account_id, "kelp note")
    social.statuses[-1].pop("visibility")  # an engine answer without visibility: fail closed
    assert sid not in {r["id"] for r in _search(client, me, "kelp", "posts")["results"]}


def test_younger_authors_posts_hidden_from_adult_strangers(client, db, make_user, social):
    adult, teen = make_user("Grown"), make_user("Tess", adult_confirmed=False, age_checked=True)
    peer = make_user("Peer", adult_confirmed=False, age_checked=True)
    sid = social.post_status(teen.mastodon_account_id, "my kelp science fair project")
    assert _search(client, adult, "kelp", "posts")["results"] == []
    assert [r["id"] for r in _search(client, peer, "kelp", "posts")["results"]] == [sid]
    assert [r["id"] for r in _search(client, teen, "kelp", "posts")["results"]] == [sid]  # own posts


def test_block_lookup_failure_makes_groups_and_posts_unavailable(client, db, make_user, social, monkeypatch):
    me, other = make_user("Me"), make_user("Other")
    groups.create_group(db, "Kelp Circle", other.id, meta={"visibility": "public"})
    db.commit()
    social.post_status(other.mastodon_account_id, "kelp post")

    def broken(db, uid):
        raise RuntimeError("moderation down")

    monkeypatch.setattr(mod_api, "blocked_ids", broken)
    body = _search(client, me, "kelp", "all")
    assert not [r for r in body["results"] if r["type"] in ("groups", "posts", "papers")]
    assert {"groups", "posts", "papers"} <= set(body["unavailable"])
