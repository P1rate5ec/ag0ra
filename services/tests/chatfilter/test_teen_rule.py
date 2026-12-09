"""Teen protection on inbound chat (audit C3), driven through the bridge's real ingest path with the fake engine."""
import pytest
from sqlalchemy import select

from agora.core import groups as core
from agora.core import sideeffects
from agora.core.models import EventLog
from agora.modules.bridge import inbound
from agora.modules.moderation.models import Report
from agora.modules.notifications.models import NotificationItem

HARVEST = "add me on whatsapp, my number is +1 555 123 4567"
_n = {"id": 5000}


def dm(sender, *others, content=HARVEST):
    _n["id"] += 1
    return {"id": _n["id"], "sender_id": int(sender.zulip_user_id), "type": "private", "content": content,
            "timestamp": 1, "display_recipient": [{"id": int(u.zulip_user_id)} for u in (sender, *others)]}


def chan(sender, channel, content=HARVEST):
    _n["id"] += 1
    return {"id": _n["id"], "sender_id": int(sender.zulip_user_id), "type": "stream", "stream_id": channel,
            "subject": "general", "content": content, "timestamp": 1}


@pytest.fixture
def people(make_user):
    adult = make_user("Adult", zulip_user_id="11")
    adult2 = make_user("Adult Two", zulip_user_id="12")
    teen = make_user("Teen", zulip_user_id="13", adult_confirmed=False, age_checked=True)
    teen2 = make_user("Teen Two", zulip_user_id="14", adult_confirmed=False, age_checked=True)
    return adult, adult2, teen, teen2


def _reports(db, mid, reason=None):
    q = select(Report).where(Report.target_id == str(mid))
    return [r for r in db.execute(q).scalars() if reason is None or r.reason == reason]


def test_adult_moving_a_teen_off_platform_is_hidden_reported_and_teen_told(db, chat, people):
    adult, _, teen, _ = people
    m = dm(adult, teen)
    assert inbound.ingest_chat_message(db, m, "poll")
    sideeffects.drain(db)
    assert chat.called("delete_message") == [((str(m["id"]),), {})]
    rep = _reports(db, m["id"], "minor")
    assert len(rep) == 1 and adult.id in rep[0].details and "contact_harvesting" in rep[0].details
    assert HARVEST not in rep[0].details  # never the text
    note = db.execute(select(NotificationItem).where(NotificationItem.user_id == teen.id,
                                                     NotificationItem.kind == "chat.hidden")).scalar_one()
    assert HARVEST not in (note.body or "")
    logged = db.execute(select(EventLog).where(EventLog.type == "chatfilter.hidden")).scalar_one()
    assert "text" not in logged.payload


def test_same_message_between_adults_is_only_flagged(db, chat, people):
    adult, adult2, _, _ = people
    m = dm(adult, adult2)
    inbound.ingest_chat_message(db, m, "poll")
    sideeffects.drain(db)
    assert chat.called("delete_message") == []
    assert [r.source for r in _reports(db, m["id"])] == ["auto"]  # the existing flag-only policy


def test_teen_sender_is_not_auto_removed(db, chat, people):
    _, _, teen, teen2 = people
    inbound.ingest_chat_message(db, dm(teen, teen2), "poll")
    sideeffects.drain(db)
    assert chat.called("delete_message") == []


def _connect(db, teen, adult):
    from agora.modules.requests import service as rq

    rq.accept(db, rq.create_request(db, teen.id, adult.id).id, adult.id)  # a younger member may ask an adult
    db.commit()


def test_spam_only_to_a_teen_is_flagged_not_hidden(db, chat, people):
    adult, _, teen, _ = people
    _connect(db, teen, adult)
    m = dm(adult, teen, content=" ".join(["https://a.example/x"] * 5))
    inbound.ingest_chat_message(db, m, "poll")
    sideeffects.drain(db)
    assert chat.called("delete_message") == [] and _reports(db, m["id"], "minor") == []


def test_harmless_message_to_a_teen_passes(db, chat, people):
    adult, _, teen, _ = people
    _connect(db, teen, adult)
    m = dm(adult, teen, content="Here is the paper we talked about, see section 3.")
    inbound.ingest_chat_message(db, m, "poll")
    sideeffects.drain(db)
    assert chat.called("delete_message") == [] and _reports(db, m["id"]) == []


def test_group_channel_with_a_teen_member(db, chat, people):
    adult, adult2, teen, _ = people
    g = core.create_group(db, "Reading circle", adult.id, kind="private")
    core.add_member(db, g.id, teen.id)
    m = chan(adult, g.zulip_channel_id, content="kys")
    inbound.ingest_chat_message(db, m, "poll")
    sideeffects.drain(db)
    assert chat.called("delete_message") == [((str(m["id"]),), {})]
    g2 = core.create_group(db, "Adults only", adult.id, kind="private")
    core.add_member(db, g2.id, adult2.id)
    m2 = chan(adult, g2.zulip_channel_id, content="kys")
    inbound.ingest_chat_message(db, m2, "poll")
    sideeffects.drain(db)
    assert len(chat.called("delete_message")) == 1


def test_webhook_route_reaches_the_teen_rule(client, db, chat, people, monkeypatch):
    monkeypatch.setenv("AGORA_ZULIP_WEBHOOK_TOKEN", "tok")
    adult, _, teen, _ = people
    m = dm(adult, teen)
    r = client.post("/v1/bridge/zulip/events", json={"token": "tok", "bot_email": "hook@z", "message": m})
    assert r.status_code == 200 and r.json()["published"] is True
    assert chat.called("delete_message") == [((str(m["id"]),), {})]  # ran after the route committed


def test_dm_to_a_teen_from_an_adult_who_may_not_reach_them_is_hidden(db, chat, people):
    """Third-pass audit N2: one may-reach rule for every contact path, chat DMs included."""
    adult, _, teen, _ = people
    m = dm(adult, teen, content="Here is the paper we talked about, see section 3.")
    inbound.ingest_chat_message(db, m, "poll")
    sideeffects.drain(db)
    assert chat.called("delete_message") == [((str(m["id"]),), {})]
    (rep,) = _reports(db, m["id"], "minor")
    assert "teen_contact" in rep.details and "section 3" not in rep.details
