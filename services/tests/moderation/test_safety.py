"""Personal safety controls: mutes, restricts, muted words, contact prefs, my reports, account status details."""
from datetime import timedelta

from agora.core import groups
from agora.core.ids import utcnow
from agora.modules.moderation import api, safety
from agora.modules.moderation.models import MutedWord
from tests.conftest import auth


def test_mute_mirrors_to_chat_and_feed_and_lists(client, db, make_user, chat, social):
    a, b = make_user("Ann"), make_user("Bob")
    assert client.post(f"/v1/moderation/mutes/{b.id}", headers=auth(a)).status_code == 201
    client.post(f"/v1/moderation/mutes/{b.id}", headers=auth(a))  # idempotent
    rows = client.get("/v1/moderation/mutes", headers=auth(a)).json()
    assert [(r["user_id"], r["display_name"]) for r in rows] == [(b.id, "Bob")]
    assert chat.called("set_muted")[-1][0] == (a.zulip_user_id, b.zulip_user_id, True)
    assert social.called("mute")[-1][0] == (a.mastodon_account_id, b.mastodon_account_id)
    db.expire_all()
    assert api.muted_ids(db, a.id) == {b.id} and api.muted_ids(db, b.id) == set()
    assert client.delete(f"/v1/moderation/mutes/{b.id}", headers=auth(a)).json() == {"removed": True}
    assert chat.called("set_muted")[-1][0][2] is False and social.called("unmute")
    assert client.post(f"/v1/moderation/mutes/{a.id}", headers=auth(a)).status_code == 400
    assert client.post("/v1/moderation/mutes/nope", headers=auth(a)).status_code == 404


def test_unmute_keeps_chat_mute_while_blocked_and_unblock_keeps_it_while_muted(client, make_user, chat):
    a, b = make_user(), make_user()
    client.post(f"/v1/moderation/blocks/{b.id}", headers=auth(a))
    client.post(f"/v1/moderation/mutes/{b.id}", headers=auth(a))
    n = len(chat.called("set_muted"))
    client.delete(f"/v1/moderation/mutes/{b.id}", headers=auth(a))
    assert len(chat.called("set_muted")) == n  # still blocked: chat stays muted
    client.post(f"/v1/moderation/mutes/{b.id}", headers=auth(a))
    n = len(chat.called("set_muted"))
    client.delete(f"/v1/moderation/blocks/{b.id}", headers=auth(a))
    assert len(chat.called("set_muted")) == n  # still muted


def test_mute_tolerates_bridge_without_mute(client, db, make_user, monkeypatch):
    from agora.core import bridge

    class Bare:  # a social bridge with no optional safety methods
        pass

    monkeypatch.setattr(bridge, "_social", Bare())
    a, b = make_user(), make_user()
    assert client.post(f"/v1/moderation/mutes/{b.id}", headers=auth(a)).status_code == 201
    assert client.post("/v1/moderation/muted-words", json={"phrase": "x"}, headers=auth(a)).status_code == 201


def test_agents_cannot_mute_or_restrict(client, make_user):
    owner = make_user()
    bot, b = make_user("Bot", is_agent=True, owner_user_id=owner.id), make_user()
    assert client.post(f"/v1/moderation/mutes/{b.id}", headers=auth(bot)).status_code == 403
    assert client.post(f"/v1/moderation/restricts/{b.id}", headers=auth(bot)).status_code == 403
    assert client.put("/v1/moderation/contact-prefs", json={"allow": "nobody"}, headers=auth(bot)).status_code == 403


def test_restrict_is_silent_and_listed(client, db, make_user):
    a, b = make_user(), make_user("Rex")
    assert client.post(f"/v1/moderation/restricts/{b.id}", headers=auth(a)).status_code == 201
    assert [r["display_name"] for r in client.get("/v1/moderation/restricts", headers=auth(a)).json()] == ["Rex"]
    db.expire_all()
    assert api.restricted_ids(db, a.id) == {b.id}
    assert api.can_request(db, b.id, a.id) == (True, "filtered")
    assert client.delete(f"/v1/moderation/restricts/{b.id}", headers=auth(a)).json() == {"removed": True}
    db.expire_all()
    assert api.can_request(db, b.id, a.id) == (True, "ok")


def test_muted_words_expiry_and_matching(client, db, make_user, social):
    a = make_user()
    r = client.post("/v1/moderation/muted-words", json={"phrase": "  Spoilers  ", "duration": "1d"}, headers=auth(a))
    assert r.status_code == 201 and r.json()["phrase"] == "spoilers" and r.json()["expires_at"]
    client.post("/v1/moderation/muted-words", json={"phrase": "crypto bro", "duration": "forever"}, headers=auth(a))
    assert client.post("/v1/moderation/muted-words", json={"phrase": "x", "duration": "2d"}, headers=auth(a)).status_code == 422
    words = client.get("/v1/moderation/muted-words", headers=auth(a)).json()
    assert {w["phrase"] for w in words} == {"spoilers", "crypto bro"}
    (acct, pushed), _ = social.called("set_filters")[-1]
    assert acct == a.mastodon_account_id and {w["phrase"] for w in pushed} == {"spoilers", "crypto bro"}
    db.expire_all()
    assert api.text_is_muted(api.muted_words(db, a.id), "No SPOILERS please")
    assert not api.text_is_muted(api.muted_words(db, a.id), "spoilersville")  # whole words only
    row = db.query(MutedWord).filter_by(user_id=a.id, phrase="spoilers").one()
    row.expires_at = utcnow() - timedelta(minutes=1)
    db.commit()
    assert api.muted_words(db, a.id) == ["crypto bro"]
    wid = client.get("/v1/moderation/muted-words", headers=auth(a)).json()[0]["id"]
    assert client.delete(f"/v1/moderation/muted-words/{wid}", headers=auth(a)).json() == {"removed": True}
    db.expire_all()
    assert api.muted_words(db, a.id) == []


def test_contact_prefs_and_can_request(client, db, make_user):
    a, b = make_user(), make_user()
    assert client.get("/v1/moderation/contact-prefs", headers=auth(a)).json() == {"allow": "everyone", "outside": "filter", "limited": False}
    r = client.put("/v1/moderation/contact-prefs", json={"allow": "groups", "outside": "refuse"}, headers=auth(a))
    assert r.json()["allow"] == "groups"
    db.expire_all()
    assert api.can_request(db, b.id, a.id) == (False, "not_accepting")
    g = groups.create_group(db, "Lab", a.id, [a.id, b.id])
    db.commit()
    assert api.can_request(db, b.id, a.id) == (True, "ok")
    g.kind = "discuss"  # self-join groups do not count
    db.commit()
    assert api.can_request(db, b.id, a.id) == (False, "not_accepting")
    safety.set_contact_prefs(db, a.id, "nobody", "filter")
    assert api.can_request(db, b.id, a.id) == (True, "filtered")
    client.post(f"/v1/moderation/blocks/{a.id}", headers=auth(b))
    db.expire_all()
    assert api.can_request(db, b.id, a.id) == (False, "blocked")


def test_contact_prefs_fields(db, make_user, monkeypatch):
    from agora.modules.matching import api as m

    a, b, c = make_user(), make_user(), make_user()
    fields = {a.id: {"physics"}, b.id: {"physics", "biology"}, c.id: {"economics"}}
    monkeypatch.setattr(m, "fields_of", lambda db, uid: fields.get(uid, set()))
    safety.set_contact_prefs(db, a.id, "fields", "refuse")
    assert api.can_request(db, b.id, a.id) == (True, "ok")
    assert api.can_request(db, c.id, a.id) == (False, "not_accepting")


def test_my_reports_show_status_and_outcome_only(client, db, make_user):
    rep, bad, mod = make_user(), make_user(), make_user()
    rid = client.post("/v1/moderation/reports", headers=auth(rep),
                      json={"kind": "user", "target_id": bad.id, "reason": "spam"}).json()["id"]
    mine = client.get("/v1/moderation/reports/mine", headers=auth(rep)).json()
    assert mine[0]["status"] == "received" and mine[0]["outcome"] is None
    client.post(f"/v1/moderation/queue/{rid}/resolve", json={"action": "warn", "note": "secret note"}, headers=auth(mod, "moderator"))
    item = client.get("/v1/moderation/reports/mine", headers=auth(rep)).json()[0]
    assert item["status"] == "resolved" and item["outcome"] == "warning"
    assert mod.id not in str(item) and "secret note" not in str(item)
    assert client.get("/v1/moderation/reports/mine", headers=auth(bad)).json() == []


def test_my_actions_include_category_content_and_appeal(client, db, make_user, social):
    rep, bad, mod = make_user(), make_user(), make_user()
    social.statuses.append({"id": "st1", "account_id": bad.mastodon_account_id, "text": "x"})  # target bound by server (N11)
    rid = client.post("/v1/moderation/reports", headers=auth(rep), json={
        "kind": "feed_status", "target_id": "st1", "reason": "harassment", "target_user_id": bad.id}).json()["id"]
    client.post(f"/v1/moderation/queue/{rid}/resolve", json={"action": "remove_content"}, headers=auth(mod, "moderator"))
    (act,) = client.get("/v1/moderation/me/actions", headers=auth(bad)).json()
    assert act["reason_category"] == "harassment" and act["content"] == {"kind": "feed_status", "target_id": "st1"}
    assert act["appeal"] is None and act["kind"] == "remove_content"
    client.post(f"/v1/moderation/actions/{act['id']}/appeal", json={"text": "context"}, headers=auth(bad))
    (act,) = client.get("/v1/moderation/me/actions", headers=auth(bad)).json()
    assert act["appeal"]["status"] == "open"
    assert "actor_id" not in act


def test_erase_and_export(db, make_user):
    from agora.modules.moderation import service

    a, b = make_user(), make_user()
    safety.mute(db, a.id, b.id)
    safety.restrict(db, a.id, b.id)
    safety.add_muted_word(db, a.id, "foo")
    out = api.export_user_data(db, a.id)["safety"]
    assert out["mutes"] == [b.id] and out["restricts"] == [b.id] and out["muted_words"][0]["phrase"] == "foo"
    service.erase_user(db, a.id)
    assert api.muted_ids(db, a.id) == set() and api.restricted_ids(db, a.id) == set() and api.muted_words(db, a.id) == []
