"""Review safety #1 (Agora side): a post written in Agora that @mentions a 13-17 member the author may not reach must
not notify them. The engine-side notification policy is tested in tests/account/test_member_gate.py."""
from __future__ import annotations

import pytest

from agora.modules.feed.mentions import SAFE_AT
from tests.conftest import auth


@pytest.fixture
def directory(social):
    accounts: dict[str, str] = {}
    social.find_accounts = lambda email=None, username=None: [{"id": accounts[username.lower()]}] \
        if username and username.lower() in accounts else []
    return accounts


def _posted(social) -> str:
    return social.called("post_status")[-1][0][1]


def test_adult_stranger_mention_of_a_minor_is_defused(client, db, make_user, social, directory):
    adult = make_user("Adult", age_checked=True)
    kid = make_user("Kid", age_checked=True, adult_confirmed=False)
    peer = make_user("Peer", age_checked=True)
    directory.update({"kid": kid.mastodon_account_id, "peer": peer.mastodon_account_id})
    r = client.post("/v1/feed/posts", json={"text": "hey @kid and @Kid, ask @peer. see https://x.org/@kid"},
                    headers=auth(adult))
    assert r.status_code == 201, r.text
    text = _posted(social)
    assert "@kid " not in text and "@Kid," not in text  # before the fix: delivered as is
    assert f"{SAFE_AT}kid " in text and f"{SAFE_AT}Kid," in text
    assert "@peer" in text and text.endswith("https://x.org/@kid")  # adults and URLs untouched


def test_mention_allowed_when_the_teen_rule_allows_it(client, db, make_user, social, directory):
    from tests.moderation.teen_helpers import chosen_group

    teacher = make_user("Teacher", age_checked=True)
    kid = make_user("Kid", age_checked=True, adult_confirmed=False)
    chosen_group(db, make_user, teacher, kid)
    directory["kid"] = kid.mastodon_account_id
    client.post("/v1/feed/posts", json={"text": "well done @kid"}, headers=auth(teacher))
    assert _posted(social) == "well done @kid"


def test_lookup_failure_defuses_every_mention(client, db, make_user, social):
    adult = make_user("Adult", age_checked=True)
    make_user("Kid", age_checked=True, adult_confirmed=False)

    def down(email=None, username=None):
        raise RuntimeError("engine down")

    social.find_accounts = down
    assert client.post("/v1/feed/posts", json={"text": "hi @someone"}, headers=auth(adult)).status_code == 201
    assert _posted(social) == f"hi {SAFE_AT}someone"


def test_no_minor_on_the_feed_means_no_lookup(client, db, make_user, social):
    adult = make_user("Adult", age_checked=True)

    def boom(email=None, username=None):
        raise AssertionError("no lookup needed")

    social.find_accounts = boom
    client.post("/v1/feed/posts", json={"text": "hi @someone"}, headers=auth(adult))
    assert _posted(social) == "hi @someone"


def test_shared_summary_mentions_are_guarded_too(client, db, make_user, social, directory):
    from agora.core import groups as core

    adult = make_user("Adult", age_checked=True)
    kid = make_user("Kid", age_checked=True, adult_confirmed=False)
    directory["kid"] = kid.mastodon_account_id
    g = core.create_group(db, "G", adult.id, [])
    db.commit()
    r = client.post(f"/v1/feed/groups/{g.id}/share-summary", json={"text": "thanks @kid"}, headers=auth(adult))
    assert r.status_code in (200, 201), r.text
    assert _posted(social) == f"thanks {SAFE_AT}kid"


def test_full_handle_mentions_are_matched_at_the_service_level(db, make_user, social, directory):
    from agora.modules.feed.mentions import guard_mentions

    adult = make_user("Adult", age_checked=True)
    kid = make_user("Kid", age_checked=True, adult_confirmed=False)
    directory["kid"] = kid.mastodon_account_id
    out = guard_mentions(db, adult, "cc @Kid@social.local", lambda a, b: False)
    assert out == f"cc {SAFE_AT}Kid@social.local"


def test_reply_mentions_are_guarded_too(client, db, make_user, social, directory):
    adult, other = make_user("Adult", age_checked=True), make_user("Other", age_checked=True)
    kid = make_user("Kid", age_checked=True, adult_confirmed=False)
    directory["kid"] = kid.mastodon_account_id
    root = client.post("/v1/feed/posts", json={"text": "a question"}, headers=auth(other)).json()["status_id"]
    r = client.post(f"/v1/feed/posts/{root}/replies", json={"text": "cc @kid"}, headers=auth(adult))
    assert r.status_code == 201, r.text
    assert _posted(social) == f"cc {SAFE_AT}kid"
