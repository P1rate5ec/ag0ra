"""End-to-end MVP loop across real modules. Only external systems are faked
(Zulip/Mastodon fake bridges, fake LLM, hashing embedder, fake ORCID/OpenAlex client)."""
from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from agora.core.config import get_settings
from agora.core.models import User
from agora.modules.account import webhook
from tests.agents.chat_helpers import post as chat_post
from tests.conftest import auth

WORKS_A = [{"external_id": "W1", "doi": "10.1/a1", "title": "Graph neural networks for protein folding",
            "abstract": "We apply graph neural networks and message passing to protein structure prediction.",
            "year": 2023, "topics": [{"name": "Protein structure", "field": "Biology"}], "coauthor_keys": ["k:x"]}]
WORKS_B = [{"external_id": "W2", "doi": "10.1/b1", "title": "Message passing graph neural networks for molecules",
            "abstract": "Graph neural networks with message passing predict protein and molecule structure.",
            "year": 2024, "topics": [{"name": "Machine learning", "field": "Computer Science"}], "coauthor_keys": ["k:x"]}]


def signup(client, sub: str, email: str, name: str) -> str:
    raw = json.dumps({"type": "REGISTER", "userId": sub, "details": {"email": email, "username": name}}).encode()
    r = client.post("/v1/account/keycloak/events", content=raw,
                    headers={"Content-Type": "application/json", **webhook.sign(raw)})
    assert r.status_code == 200, r.text
    return r.json()["user_id"]


def link_feed(client, social, uid: str, email: str) -> None:
    """The member signs in to the feed engine through Keycloak (the engine makes the account) and consents."""
    from urllib.parse import parse_qs, urlparse

    r = client.post("/v1/account/feed/link", headers=auth(uid))
    assert r.status_code == 200, r.text
    state = parse_qs(urlparse(r.json()["authorize_url"]).query)["state"][0]
    social.link_identities[f"code-{uid}"] = {"email": email}
    r = client.get("/v1/account/feed/callback", params={"state": state, "code": f"code-{uid}"})
    assert r.status_code == 200 and r.json()["linked"], r.text


def onboard(client, uid: str, name: str, fields: list[str], methods: list[str], topics: list[str]) -> None:
    h = auth(uid)
    assert client.post("/v1/account/confirm-age", headers=h, json={"birth_date": "1990-01-01"}).status_code == 200
    steps = [
        ("basics", {"display_name": name, "bio": f"{name} studies graph neural networks", "languages": ["English"]}),
        # public research fields, so a stranger's suggestion card may name them (third-pass N4)
        ("research", {"fields": fields, "methods": methods, "topics": topics,
                      "visibility": {"fields": "public", "methods": "public", "topics": "public"}}),
        ("goals", {"career_stage": "postdoc", "goals": ["collaborate"]}),
        ("open", {"open_questions": ["How do message passing networks scale?"]}),
    ]
    for step, data in steps:
        r = client.put("/v1/profile/onboarding", headers=h, json={"step": step, "data": data})
        assert r.status_code == 200, r.text


@pytest.fixture
def world(client, db, chat, social):
    from agora.modules.integrations.clients_more import FakeClient, reset_clients, set_client

    fake = FakeClient(works={"A-orcid": WORKS_A, "B-orcid": WORKS_B})
    set_client("openalex", fake)
    set_client("orcid", fake)
    yield {"client": client, "db": db, "chat": chat, "social": social, "fake": fake}
    reset_clients()


def test_mvp_loop(world):
    client = world["client"]
    assert get_settings().dev_auth

    # 1. sign-up -> age check -> chat account provisioned (third-pass N5: nothing on an engine before the age check);
    # the feed account is linked after the member's first SSO sign-in there
    a = signup(client, "kc-a", "ada@example.org", "ada")
    b = signup(client, "kc-b", "bo@example.org", "bo")
    assert client.get("/v1/account/me", headers=auth(a)).json()["provisioning"]["zulip"] == "pending"
    assert client.get("/v1/groups", headers=auth(a)).status_code == 403  # one front door: the age check comes first
    for uid in (a, b):
        assert client.post("/v1/account/confirm-age", headers=auth(uid), json={"birth_date": "1990-01-01"}).status_code == 200
    assert client.get("/v1/account/me", headers=auth(a)).json()["provisioning"] == {"zulip": "ok", "mastodon": "not_linked"}
    link_feed(client, world["social"], a, "ada@example.org")
    link_feed(client, world["social"], b, "bo@example.org")
    me = client.get("/v1/account/me", headers=auth(a)).json()
    assert me["provisioning"] == {"zulip": "ok", "mastodon": "ok"}
    assert me["zulip_user_id"] and me["mastodon_account_id"]

    # 2. onboarding profile
    onboard(client, a, "Ada", ["Biology"], ["graph neural networks", "message passing"], ["protein folding"])
    onboard(client, b, "Bo", ["Computer Science"], ["graph neural networks", "message passing"], ["molecules"])

    # 3. ORCID/OpenAlex import with a fake client
    for uid, acct in ((a, "A-orcid"), (b, "B-orcid")):
        h = auth(uid)
        r = client.post("/v1/integrations/openalex/connect", headers=h, json={"consent": True, "account_id": acct})
        assert r.status_code in (200, 201), r.text
        r = client.post("/v1/integrations/openalex/sync", headers=h, json={})
        assert r.status_code == 200, r.text
        assert r.json()["count"] == 1

    # 4. fingerprint -> suggestions with cross-field match and a why line
    r = client.get("/v1/matching/suggestions", headers=auth(a))
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    card = next(i for i in items if i["user_id"] == b)
    assert card["cross_field"] and card["why"]
    STATE.update(a=a, b=b)
    _continue_loop(world, a, b)


STATE: dict[str, str] = {}


def _continue_loop(world, a: str, b: str) -> None:
    client, db, chat = world["client"], world["db"], world["chat"]
    from agora.modules.matching.models import Outcome

    # 5. connect request -> accept -> DM with starter questions and a Jitsi link
    r = client.post("/v1/requests", headers=auth(a), json={"to_user_id": b, "note": "Your GNN work fits my protein data."})
    assert r.status_code == 201, r.text
    req_id = r.json()["id"]
    assert req_id in str(client.get("/v1/requests/incoming", headers=auth(b)).json())
    r = client.post(f"/v1/requests/{req_id}/accept", headers=auth(b))
    assert r.status_code == 200, r.text
    iv = r.json()["interview"]
    dm = chat.messages[iv["conversation_id"]][0]["content"]
    assert "1. " in dm and "Jitsi" in dm and iv["jitsi_url"] in dm
    za, zb = (db.get(User, u).zulip_user_id for u in (a, b))
    assert sorted(chat.channels[iv["conversation_id"]]["members"]) == sorted([za, zb])

    # 6. fit rating -> matching learns (outcomes recorded for request, accept and fit)
    r = client.post(f"/v1/requests/interviews/{iv['id']}/rate", headers=auth(a), json={"good_fit": True})
    assert r.status_code == 200, r.text
    db.expire_all()
    kinds = {o.kind for o in db.execute(select(Outcome)).scalars()}
    assert {"request_sent", "request_accepted", "fit_good"} <= kinds

    STATE["iv"] = iv["id"]
    _group_part(world, a, b)


def _group_part(world, a: str, b: str) -> None:
    client, db, chat, social = world["client"], world["db"], world["chat"], world["social"]
    from agora.core.models import Group

    # 7. group created -> group assistant answers and summarises
    r = client.post("/v1/groups", headers=auth(a), json={"name": "GNN x proteins", "member_ids": [b], "ai_policy": "post", "confirm_post": True})
    assert r.status_code == 201, r.text
    gid = r.json()["id"]
    channel = db.get(Group, gid).zulip_channel_id
    assert channel and sorted(chat.channels[channel]["members"]) == sorted(db.get(User, u).zulip_user_id for u in (a, b))
    assert client.post(f"/v1/agents/groups/{gid}/assistant", headers=auth(a), json={"enabled": True}).status_code == 200
    for u in (a, b):  # review safety #5: AI reads only members who turned AI on themselves
        assert client.put("/v1/agents/settings", headers=auth(u), json={"ai_opt_in": True}).status_code == 200
    # posted as the members, with real engine timestamps (AI context is forward-only per sender, third-pass N9)
    chat_post(chat, channel, "general", db.get(User, a), "Let us read the AlphaFold paper first.")
    chat_post(chat, channel, "general", db.get(User, b), "Agreed, then message passing on contact maps.")
    r = client.post(f"/v1/agents/groups/{gid}/ask", headers=auth(b), json={"text": "summarize", "topic": "general", "post": True})
    assert r.status_code == 200, r.text
    assert "AlphaFold" in r.json()["answer"] and r.json()["delivered"] == "posted"
    r = client.post(f"/v1/agents/groups/{gid}/ask", headers=auth(a), json={"text": "What is a contact map?"})
    assert r.status_code == 200 and r.json()["answer"], r.text

    # 8. feed post (Mastodon webhook) is indexed, For You ranks it, Discuss opens a group
    acct_b = db.get(User, b).mastodon_account_id
    sid = social.post_status(acct_b, "New preprint: message passing networks for protein contact maps")
    _mastodon_webhook(client, social.get_status(sid))
    from agora.modules.feed.models import FeedPost

    assert db.execute(select(FeedPost).where(FeedPost.status_id == sid)).scalar_one().user_id == b
    r = client.get("/v1/feed/for-you", headers=auth(a))
    assert r.status_code == 200, r.text
    ranked = r.json()["items"] if isinstance(r.json(), dict) else r.json()
    assert sid in [str(i.get("id") or i.get("status_id")) for i in ranked]
    r = client.post(f"/v1/feed/posts/{sid}/discuss", headers=auth(a))
    assert r.status_code in (200, 201), r.text
    assert db.get(Group, r.json()["group_id"]).kind == "discuss"

    # 9. notifications arrive in the merged list (connect request, accepted, group invite or similar)
    r = client.get("/v1/notifications", headers=auth(b))
    kinds = {i["kind"] for i in r.json()["items"]}
    assert "connect_request" in kinds and r.json()["unread_count"] >= 1, kinds
    STATE["gid"] = gid
    STATE["sid"] = sid
    _safety_part(world, a, b)


def _mastodon_webhook(client, status: dict) -> None:
    import hashlib
    import hmac
    import json as _json
    from datetime import UTC, datetime

    body = _json.dumps({"event": "status.created", "created_at": datetime.now(UTC).isoformat(), "object": {
        "id": status["id"], "account": {"id": status["account_id"]}, "content": status["text"], "url": status["url"],
        "created_at": status["created_at"], "visibility": "public"}}).encode()
    sig = "sha256=" + hmac.new(get_settings().internal_webhook_secret.encode(), body, hashlib.sha256).hexdigest()
    r = client.post("/v1/bridge/mastodon/events", content=body, headers={"x-hub-signature": sig, "content-type": "application/json"})
    assert r.status_code == 200 and r.json()["published"], r.text


def _safety_part(world, a: str, b: str) -> None:
    client, db, chat, social = world["client"], world["db"], world["chat"], world["social"]
    ua, ub = db.get(User, a), db.get(User, b)

    # 10. block removes the pair everywhere
    r = client.post(f"/v1/moderation/blocks/{b}", headers=auth(a))
    assert r.status_code == 201, r.text
    assert b not in [c if isinstance(c, str) else c.get("user_id") for c in _items(client.get("/v1/requests/connections", headers=auth(a)))]
    assert b not in [i["user_id"] for i in client.get("/v1/matching/suggestions", headers=auth(a)).json()["items"]]
    assert a not in [i["user_id"] for i in client.get("/v1/matching/suggestions", headers=auth(b)).json()["items"]]
    ranked = _items(client.get("/v1/feed/for-you", headers=auth(a)))
    assert STATE["sid"] not in [str(i.get("id") or i.get("status_id")) for i in ranked]
    assert client.post("/v1/requests", headers=auth(b), json={"to_user_id": a}).status_code in (403, 404, 400, 409)
    assert chat.called("set_muted") and social.called("block")
    assert (ua.mastodon_account_id, ub.mastodon_account_id) in [args for args, _ in social.called("block")]

    # 11. report lands in the queue
    r = client.post("/v1/moderation/reports", headers=auth(a),
                    json={"kind": "user", "target_id": b, "reason": "harassment", "target_user_id": b})
    assert r.status_code == 201, r.text
    mod = _staff(world)
    queue = client.get("/v1/moderation/queue", headers=auth(mod, "moderator")).json()
    assert any(q.get("target_id") == b for q in queue)

    # 12. data export contains every module's data
    _export_and_delete(world, a, b)


def _items(resp) -> list:
    body = resp.json()
    return body.get("items", body.get("connections", [])) if isinstance(body, dict) else body


def _staff(world) -> str:
    db = world["db"]
    u = User(display_name="Mod", email="mod@example.org", adult_confirmed=True)
    db.add(u)
    db.commit()
    return u.id


MUST_EXPORT = ("account", "profile", "integrations", "matching", "requests", "moderation", "feed", "notifications", "agents")


def _export_and_delete(world, a: str, b: str) -> None:
    client, db, chat, social = world["client"], world["db"], world["chat"], world["social"]
    r = client.post("/v1/account/export", headers=auth(a))
    assert r.status_code in (200, 201, 202), r.text
    export = r.json()
    mods = export["modules"]
    assert not export["errors"], export["errors"]
    for name in MUST_EXPORT:
        assert mods.get(name), f"export missing data from {name}"
    assert "Graph neural networks for protein folding" in str(mods["integrations"])

    # 13. account deletion erases it everywhere
    ua = db.get(User, a)
    zid, mid = ua.zulip_user_id, ua.mastodon_account_id
    r = client.delete("/v1/account/me?now=true", headers=auth(a))  # immediate erasure (default has a 30-day grace)
    assert r.status_code in (200, 204), r.text
    assert client.get("/v1/account/me", headers=auth(a)).status_code in (401, 403)
    assert (zid,) in [args for args, _ in chat.called("deactivate_user")]
    assert (mid,) in [args for args, _ in social.called("delete_account")]
    db.expire_all()
    from agora.modules.account import api as account_api

    assert account_api.erasure_status(db, a)["deleted"] is True  # every step, incl. chat/feed/Keycloak, is done
    leftovers = rows_referencing(db, a)
    assert not leftovers, f"rows still referencing the deleted user: {leftovers}"


# Tables that may keep the id by design (audit trails, tombstones, the core user row itself).
KEEP = {"users", "event_log", "moderation_audit", "moderation_reports", "moderation_actions", "agents_audit",
        "account_provisioning", "core_job_runs",
        # The erasure completion record (audit H4): ids and step statuses only, it proves the deletion finished.
        "account_erasures",
        # Staff access audit is append-only by design and survives member deletion (ids only, no content):
        # see agora/modules/staffaudit/models.py and docs/security/STAFF_ACCESS.md.
        "staffaudit_access", "staffaudit_subjects"}


def rows_referencing(db, user_id: str) -> dict[str, int]:
    from sqlalchemy import String, func, or_

    from agora.core.db import Base

    out: dict[str, int] = {}
    for table in Base.metadata.sorted_tables:
        if table.name in KEEP:
            continue
        cols = [c for c in table.columns if isinstance(c.type, String) and (c.name.endswith("user_id") or c.name in (
            "owner_id", "blocker_id", "blocked_id", "rater_id", "user_a", "user_b", "created_by", "reporter_id"))]
        if not cols:
            continue
        n = db.execute(select(func.count()).select_from(table).where(or_(*[c == user_id for c in cols]))).scalar()
        if n:
            out[table.name] = n
    return out


def test_agent_drafted_intro_becomes_real_request_after_human_approval(client, make_user, db):
    """Seam: agents could not create connect requests (requests.api lacked create/accept)."""
    from agora.modules.requests.models import ConnectRequest

    a, b = make_user("Ada"), make_user("Bo")
    assert client.put("/v1/agents/settings", headers=auth(a), json={"ai_opt_in": True}).status_code == 200
    assert client.post("/v1/agents/personal", headers=auth(a), json={}).status_code in (200, 201)
    r = client.post("/v1/agents/personal/drafts", headers=auth(a),
                    json={"kind": "intro_note", "instructions": "say hi", "target_user_id": b.id})
    assert r.status_code in (200, 201), r.text
    approval_id = r.json()["id"]
    assert db.execute(select(ConnectRequest)).first() is None  # nothing happens before the human approves
    r = client.post(f"/v1/agents/approvals/{approval_id}/approve", headers=auth(a), json={})
    assert r.status_code == 200, r.text
    db.expire_all()
    req = db.execute(select(ConnectRequest)).scalar_one()
    assert (req.from_user_id, req.to_user_id, req.status) == (a.id, b.id, "pending")
