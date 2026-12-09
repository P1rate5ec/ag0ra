"""Audit H2/M8: blocks and bans reach the engines after commit through the outbox, and failures are retried."""
from agora.core import sideeffects
from agora.core.sideeffects import SideEffect
from agora.modules.moderation import api, service


def test_block_survives_engine_outage_and_is_retried(db, make_user, chat, social, monkeypatch):
    a, b = make_user(), make_user()

    def down(*x):
        raise ConnectionError("feed down")

    monkeypatch.setattr(social, "block", down)
    service.block(db, a.id, b.id)
    out = sideeffects.drain(db)
    assert out == {"done": 1, "retry": 1, "dead": 0, "missing": 0}  # chat applied, feed queued for retry
    assert api.is_blocked(db, a.id, b.id)  # the Agora block stands regardless
    assert b.zulip_user_id in chat.list_muted(a.zulip_user_id)
    monkeypatch.undo()
    assert sideeffects.drain(db)["done"] == 1
    assert social.list_blocks(a.mastodon_account_id) == [b.mastodon_account_id]


def test_rolled_back_block_never_reaches_engines(db, make_user, chat, social):
    a, b = make_user(), make_user()
    service.block(db, a.id, b.id)
    db.rollback()
    assert chat.called("set_muted") == [] and social.called("block") == []
    assert db.query(SideEffect).count() == 0


def test_late_retry_of_a_lifted_block_does_not_reapply_it(db, make_user, chat, social):
    a, b = make_user(), make_user()
    service.block(db, a.id, b.id)
    service.unblock(db, a.id, b.id)  # before any engine call ran: both keys dedupe to one pending row each
    sideeffects.drain(db)
    assert social.called("block") == [] and social.list_blocks(a.mastodon_account_id) == []
    assert a.zulip_user_id not in chat.mutes or b.zulip_user_id not in chat.list_muted(a.zulip_user_id)


def test_ban_queues_engine_deactivation_with_retry(db, make_user, chat, social, monkeypatch):
    # (account.handlers also reacts to user.banned; this is moderation's own retried, idempotent path)
    bad, mod = make_user(), make_user()
    monkeypatch.setattr(chat, "deactivate_user", lambda *x: (_ for _ in ()).throw(ConnectionError("down")))
    service.ban_user(db, bad.id, mod.id)
    kinds = {r.kind: r for r in db.query(SideEffect).all()}
    assert {service.CHAT_DEACTIVATE, service.FEED_SUSPEND} <= set(kinds)
    sideeffects.drain(db)
    assert kinds[service.CHAT_DEACTIVATE].status == "pending" and kinds[service.FEED_SUSPEND].status == "done"
    monkeypatch.undo()
    sideeffects.drain(db)
    assert kinds[service.CHAT_DEACTIVATE].status == "done"
    assert (bad.zulip_user_id,) in [a for a, _ in chat.called("deactivate_user")]
