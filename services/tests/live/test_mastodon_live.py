"""The Mastodon bridge against a real Mastodon (the repo's mastodon.env plus harness overrides). Skipped unless
AGORA_LIVE_MASTODON_URL, AGORA_LIVE_MASTODON_ADMIN_TOKEN and AGORA_LIVE_MASTODON_APP_TOKEN are set (the live-local
harness sets them)."""
from __future__ import annotations

import os
import secrets
import time

import pytest

from agora.modules.bridge.mastodon_client import MastodonBridge
from agora.modules.bridge.token_store import InMemoryTokenStore

URL = os.environ.get("AGORA_LIVE_MASTODON_URL", "")
ADMIN = os.environ.get("AGORA_LIVE_MASTODON_ADMIN_TOKEN", "")
APP = os.environ.get("AGORA_LIVE_MASTODON_APP_TOKEN", "")
# "id:token,..." for accounts that exist the way SSO sign-in creates them (see infra/live-local/mastodon/bootstrap.rb)
PEOPLE = [p.split(":", 1) for p in os.environ.get("AGORA_LIVE_MASTODON_PEOPLE", "").split(",") if ":" in p]
pytestmark = pytest.mark.skipif(not (URL and ADMIN and APP), reason="needs a live Mastodon (scripts/live_local.sh)")


@pytest.fixture
def bridge() -> MastodonBridge:
    store = InMemoryTokenStore()
    for account_id, token in PEOPLE:
        store.set(account_id, token)
    return MastodonBridge(URL, ADMIN, store, app_token=APP)


@pytest.fixture
def people() -> list[str]:
    if len(PEOPLE) < 4:
        pytest.skip("needs AGORA_LIVE_MASTODON_PEOPLE with 4 accounts")
    return [account_id for account_id, _ in PEOPLE]


@pytest.mark.xfail(strict=True, reason="LIVE-002: API sign-up is closed by OMNIAUTH_ONLY=true; no longer the provisioning path (see test_feed_sso_live.py)")
def test_create_account_through_the_api(bridge):
    """The old provisioning path: POST /api/v1/accounts with an app token. Fails on the real stack's settings
    (OMNIAUTH_ONLY=true closes API sign-up; docs/DEFECTS.md LIVE-002), which is why accounts now come from SSO."""
    handle = f"prov{secrets.token_hex(3)}"
    bridge.create_account(handle, f"{handle}@agora-test.example", "Provisioned Tester")


def _eventually(fn, tries: int = 20, wait: float = 0.5):
    for _ in range(tries):
        out = fn()
        if out:
            return out
        time.sleep(wait)
    return fn()


def test_account_profile_post_and_timelines(bridge, people):
    alice, bob = people[0], people[1]
    bridge.update_profile(alice, {"display_name": "Alice A.", "note": "Protein folding"})
    bridge.follow(bob, alice)
    assert alice in bridge.following(bob)
    sid = bridge.post_status(alice, "Hello from the Agora bridge test")
    assert bridge.get_status(sid)["text"].startswith("Hello from the Agora bridge test")
    home = _eventually(lambda: [s for s in bridge.home_timeline(bob) if s["id"] == sid])  # fan-out runs in sidekiq
    assert home, "bob's home timeline never showed alice's post"
    bridge.delete_status(sid, alice)
    assert bridge.get_status(sid) is None


def test_block_and_moderation(bridge, people):
    alice, bob = people[2], people[3]
    bridge.follow(bob, alice)
    bridge.block(alice, bob)
    assert alice not in bridge.following(bob)  # a block removes the follow
    bridge.unblock(alice, bob)
    bridge.suspend_account(bob)
    bridge.unsuspend_account(bob)
