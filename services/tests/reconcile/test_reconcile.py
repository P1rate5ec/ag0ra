"""Nightly reconciliation with the fake bridges: repairs a dropped channel membership, a stale one, missing blocks
and stray engine blocks; falls back to re-apply when the bridge cannot list."""
from agora import jobs
from agora.core import groups, sideeffects
from agora.core.ids import utcnow
from agora.core.models import GroupMember
from agora.modules.moderation.models import Block
from agora.modules.reconcile import service
from tests.conftest import auth


def _group(db, make_user):
    a, b, c = make_user("A"), make_user("B"), make_user("C")
    g = groups.create_group(db, "G", a.id, [b.id, c.id])
    db.commit()
    return g, a, b, c


def test_repairs_dropped_and_stale_channel_membership(db, make_user, chat):
    g, a, b, c = _group(db, make_user)
    members = chat.channels[g.zulip_channel_id]["members"]
    members.remove(b.zulip_user_id)  # the engine lost B (e.g. a failed add)
    db.query(GroupMember).filter_by(group_id=g.id, user_id=c.id).one().left_at = utcnow()  # C left; engine kept C
    db.flush()
    out = service.run_nightly(db)
    assert out["groups"]["queued"] == 1 and out["groups"]["engine_listing"] is True
    sideeffects.drain(db)
    now = chat.channels[g.zulip_channel_id]["members"]
    assert b.zulip_user_id in now and c.zulip_user_id not in now and a.zulip_user_id in now
    assert service.run_nightly(db)["groups"]["queued"] == 0  # in line now: nothing more to do


def test_repairs_missing_block_and_lifts_stray_engine_block(db, make_user, chat, social):
    a, b, c = make_user("A"), make_user("B"), make_user("C")
    db.add(Block(blocker_id=a.id, blocked_id=b.id))  # in Agora, never reached the engines
    social.block(a.mastodon_account_id, c.mastodon_account_id)  # on the feed engine, not in Agora
    db.flush()
    out = service.run_nightly(db)
    assert out["blocks"]["queued"] == 3, out  # chat + feed for A->B, feed unblock for A->C
    sideeffects.drain(db)
    assert b.zulip_user_id in chat.list_muted(a.zulip_user_id)
    assert social.list_blocks(a.mastodon_account_id) == [b.mastodon_account_id]
    assert service.run_nightly(db)["blocks"]["queued"] == 0


def test_block_route_reaches_engines_and_reconcile_has_nothing_to_do(client, db, make_user, chat, social):
    a, b = make_user(), make_user()
    assert client.post(f"/v1/moderation/blocks/{b.id}", headers=auth(a)).status_code == 201
    assert social.list_blocks(a.mastodon_account_id) == [b.mastodon_account_id]
    assert service.run_nightly(db)["blocks"]["queued"] == 0


def test_without_list_methods_reapplies(db, make_user, chat, social, monkeypatch):
    g, a, b, _c = _group(db, make_user)
    chat.channels[g.zulip_channel_id]["members"].remove(b.zulip_user_id)
    monkeypatch.setattr(type(chat), "list_channel_members", None)
    monkeypatch.setattr(type(chat), "list_muted", None)
    monkeypatch.setattr(type(social), "list_blocks", None)
    db.add(Block(blocker_id=a.id, blocked_id=b.id))
    db.flush()
    out = service.run_nightly(db)
    assert out["groups"]["engine_listing"] is False and out["groups"]["queued"] == 1
    assert out["blocks"]["queued"] == 2  # no completed engine call on record for this block yet
    sideeffects.drain(db)
    assert b.zulip_user_id in chat.channels[g.zulip_channel_id]["members"]
    assert social.called("block")
    assert service.run_nightly(db)["blocks"]["queued"] == 0  # engine calls done: not re-queued


def test_job_is_registered_daily_and_route_is_admin_only(client, make_user):
    job = next(j for j in jobs.all_jobs() if j.name == "reconcile.nightly")
    assert job.available and job.interval == jobs.DAY
    u = make_user()
    assert client.post("/v1/reconcile/run", headers=auth(u)).status_code == 403
