"""Third-pass audit N13 (PoC B4): making a field private later must remove it from the chat and feed profiles.
Fake bridges for the outbox path; the real engine clients are driven with a stubbed `_call` to see the exact request
they would send (no network). Not verified against live Zulip/Mastodon."""
from __future__ import annotations

import pytest

from agora.core import sideeffects
from agora.core.models import User
from agora.modules.profile import mirror
from agora.modules.profile.models import Profile
from tests.conftest import auth


def _last(bridge, name="update_profile"):
    return bridge.called(name)[-1][0]


def test_retracting_public_fields_clears_them_in_both_engines(client, make_user, chat, social, monkeypatch):
    monkeypatch.setenv("AGORA_ZULIP_FIELD_IDS", "bio=1,research=2")
    u = make_user("Dana")
    r = client.patch("/v1/profile/me", headers=auth(u), json={
        "bio": "working on unpublished X", "fields": ["virology"], "visibility": {"bio": "public", "fields": "public"}})
    assert r.status_code == 200
    assert _last(chat)[1]["bio"] == "working on unpublished X" and _last(chat)[1]["research"] == "virology"
    client.patch("/v1/profile/me", headers=auth(u), json={"visibility": {"bio": "private", "fields": "private"}})
    zid, z = _last(chat)
    assert zid == u.zulip_user_id and z["bio"] == "" and z["research"] == ""
    _, m = _last(social)
    assert m["note"] == "" and len(m["fields"]) == mirror.MAX_FEED_FIELDS
    assert all(f == {"name": "", "value": ""} for f in m["fields"])

    # What the real chat client sends: the custom fields with empty values (the engine removes empty values).
    from agora.modules.bridge.zulip_client import ZulipBridge

    sent: dict = {}
    zc = ZulipBridge.__new__(ZulipBridge)
    zc._call = lambda method, path, **kw: sent.update({"path": path, **kw}) or {}  # type: ignore[method-assign]
    zc.update_profile(zid, z)
    assert '"value": ""' in sent["data"]["profile_data"] and '"id": 1' in sent["data"]["profile_data"]

    # What the real feed client sends: four blank metadata pairs (the engine replaces its list -> cleared).
    from agora.modules.bridge.mastodon_client import MastodonBridge

    msent: dict = {}
    mc = MastodonBridge.__new__(MastodonBridge)
    mc._user_token = lambda acct: "tok"  # type: ignore[method-assign]
    mc._call = lambda method, path, token, **kw: msent.update(kw) or {}  # type: ignore[method-assign]
    mc.update_profile("ma1", m)
    assert msent["data"]["note"] == ""
    assert msent["data"]["fields_attributes[0][name]"] == "" and msent["data"]["fields_attributes[3][value]"] == ""


def test_mirror_runs_after_commit_and_a_failing_engine_is_retried(client, db, make_user, chat, monkeypatch):
    """Failure injection: the chat engine is down. The profile change still commits; the mirror stays pending in the
    outbox with the error type recorded, and a later run (engine back) sends the CURRENT state."""
    u = make_user("Eve")
    calls = {"n": 0}

    def down(*a, **k):
        calls["n"] += 1
        raise RuntimeError("engine down")

    monkeypatch.setattr(chat, "update_profile", down)
    r = client.patch("/v1/profile/me", headers=auth(u), json={"bio": "first", "visibility": {"bio": "public"}})
    assert r.status_code == 200 and calls["n"] == 1
    db.expire_all()
    assert db.query(Profile).filter_by(user_id=u.id).one().bio == "first"
    row = db.query(sideeffects.SideEffect).filter_by(kind=mirror.KIND).one()
    assert row.status == "pending" and row.last_error == "RuntimeError"
    monkeypatch.undo()
    db.query(Profile).filter_by(user_id=u.id).one().visibility = {"bio": "private"}
    db.commit()
    sideeffects.drain(db)
    assert _last(chat)[1]["bio"] == ""  # the retry sends what is true now, not the stale value


def test_reconcile_job_requeues_each_member_once_a_day(db, make_user, chat):
    u = make_user("Finn")
    db.add(Profile(user_id=u.id, display_name="Finn", bio="b", visibility={"bio": "public"}, agent_shareable={}, onboarding={}))
    db.commit()
    assert mirror.reconcile_mirrors(db)["queued"] == 1
    assert mirror.reconcile_mirrors(db)["queued"] == 0  # checked within the day
    sideeffects.drain(db)
    assert _last(chat)[1]["bio"] == "b"


@pytest.mark.parametrize("status", ["deleted"])
def test_deleted_member_is_not_mirrored(db, make_user, chat, status):
    u = make_user("Gus")
    db.add(Profile(user_id=u.id, display_name="Gus", bio="b", visibility={}, agent_shareable={}, onboarding={}))
    db.get(User, u.id).status = status
    db.commit()
    mirror.run(db, {"user_id": u.id})
    assert chat.called("update_profile") == []
