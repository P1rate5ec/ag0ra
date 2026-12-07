import pytest

from agora.core import groups
from agora.core.models import EventLog, User
from agora.modules.payments import api
from agora.modules.payments import router as prouter
from agora.modules.payments.providers import get_provider
from tests.conftest import auth


@pytest.fixture
def world(db, make_user):
    a, b, c, outsider = make_user("A"), make_user("B"), make_user("C"), make_user("Out")
    g = groups.create_group(db, "G", a.id, [b.id, c.id], ai_policy="read")
    db.commit()
    return g, a, b, c, outsider


@pytest.fixture(autouse=True)
def no_vote(monkeypatch):
    monkeypatch.setattr(prouter, "charter_requires_vote", lambda db, gid: False)


def _pay(client, checkout_id_ref_url):
    fake = get_provider("fake")
    ref = checkout_id_ref_url.rsplit("/", 1)[-1]
    body, headers = fake.make_webhook(ref)
    return client.post("/v1/payments/webhooks/fake", content=body, headers=headers)


def test_wallet_view_members_only(client, world):
    g, a, b, _c, out = world
    r = client.get(f"/v1/payments/groups/{g.id}/wallet", headers=auth(a))
    assert r.status_code == 200 and r.json()["balance_minor"] == 0 and "not by Agora" in r.json()["notice"]
    wid = r.json()["wallet_id"]
    assert client.get(f"/v1/payments/groups/{g.id}/wallet", headers=auth(out)).status_code == 403
    assert client.get(f"/v1/payments/wallets/{wid}/ledger", headers=auth(out)).status_code == 403
    assert client.post(f"/v1/payments/wallets/{wid}/checkout", json={"amount_minor": 100}, headers=auth(out)).status_code == 403
    me = client.get("/v1/payments/me/wallet", headers=auth(b)).json()["wallet_id"]
    assert client.get(f"/v1/payments/wallets/{me}/ledger", headers=auth(a)).status_code == 403


def test_topup_checkout_and_webhook_flow(client, world, db):
    g, a, *_ = world
    wid = client.get(f"/v1/payments/groups/{g.id}/wallet", headers=auth(a)).json()["wallet_id"]
    for bad in [0, -100, 1.5, "100"]:
        assert client.post(f"/v1/payments/wallets/{wid}/checkout", json={"amount_minor": bad}, headers=auth(a)).status_code == 422
    r = client.post(f"/v1/payments/wallets/{wid}/checkout", json={"amount_minor": 2500, "method": "crypto"}, headers=auth(a))
    assert r.status_code == 200 and r.json()["url"].startswith("https://") and r.json()["status"] == "pending"
    assert api.wallet_balance(db, wid) == 0  # nothing credited before the webhook
    assert _pay(client, r.json()["url"]).json()["status"] == "paid"
    assert _pay(client, r.json()["url"]).json()["status"] == "paid"  # replay
    db.expire_all()
    assert api.wallet_balance(db, wid) == 2500
    hist = client.get(f"/v1/payments/wallets/{wid}/ledger", headers=auth(a)).json()["entries"]
    assert [e["amount_minor"] for e in hist] == [2500]


def test_webhook_bad_signature_rejected(client, world, db):
    g, a, *_ = world
    wid = client.get(f"/v1/payments/groups/{g.id}/wallet", headers=auth(a)).json()["wallet_id"]
    url = client.post(f"/v1/payments/wallets/{wid}/checkout", json={"amount_minor": 100}, headers=auth(a)).json()["url"]
    body, _ = get_provider("fake").make_webhook(url.rsplit("/", 1)[-1])
    r = client.post("/v1/payments/webhooks/fake", content=body, headers={"x-fake-signature": "00"})
    assert r.status_code == 400
    assert client.post("/v1/payments/webhooks/stripe", content=b"{}", headers={}).status_code == 404  # not configured
    db.expire_all()
    assert api.wallet_balance(db, wid) == 0


def test_agents_cannot_pay(client, world, db):
    g, a, *_ = world
    bot = User(display_name="Bot", is_agent=True, owner_user_id=a.id, adult_confirmed=True)
    db.add(bot)
    db.commit()
    groups.add_member(db, g.id, bot.id)
    db.commit()
    wid = client.get(f"/v1/payments/groups/{g.id}/wallet", headers=auth(bot)).json()["wallet_id"]
    assert client.post(f"/v1/payments/wallets/{wid}/checkout", json={"amount_minor": 100}, headers=auth(bot)).status_code == 403


def test_plan_crud_contributions_and_sponsor(client, world, db):
    g, a, b, c, out = world
    body = {"mode": "custom", "monthly_amount_minor": 1000, "shares_bps": {a.id: 5000, b.id: 3000, c.id: 2000}}
    assert client.post(f"/v1/payments/groups/{g.id}/plans", json=body, headers=auth(b)).status_code == 403  # not admin
    bad = {**body, "shares_bps": {a.id: 5000, b.id: 3000}}
    assert client.post(f"/v1/payments/groups/{g.id}/plans", json=bad, headers=auth(a)).status_code == 400
    r = client.post(f"/v1/payments/groups/{g.id}/plans", json=body, headers=auth(a))
    assert r.status_code == 201, r.text
    plan = r.json()
    assert plan["amounts"] == {a.id: 500, b.id: 300, c.id: 200}
    r = client.patch(f"/v1/payments/plans/{plan['plan_id']}", json={"mode": "equal"}, headers=auth(a))
    assert r.status_code == 200 and sum(r.json()["amounts"].values()) == 1000
    assert client.get(f"/v1/payments/groups/{g.id}/plans", headers=auth(out)).status_code == 403
    assert client.post(f"/v1/payments/groups/{g.id}/contributions/open?period=2026-12", headers=auth(a)).json()["opened"] == 3
    rows = client.get(f"/v1/payments/groups/{g.id}/contributions?period=2026-12", headers=auth(b)).json()
    c_row = next(x for x in rows if x["user_id"] == c.id)
    # b sponsors c's share
    assert client.post(f"/v1/payments/contributions/{c_row['contribution_id']}/checkout", json={}, headers=auth(out)).status_code == 403
    r = client.post(f"/v1/payments/contributions/{c_row['contribution_id']}/checkout", json={}, headers=auth(b))
    assert r.status_code == 200
    _pay(client, r.json()["url"])
    rows = client.get(f"/v1/payments/groups/{g.id}/contributions?period=2026-12", headers=auth(c)).json()
    c_row = next(x for x in rows if x["user_id"] == c.id)
    assert c_row["status"] == "paid" and c_row["paid_by"] == b.id
    assert client.delete(f"/v1/payments/plans/{plan['plan_id']}", headers=auth(a)).json()["status"] == "deactivated"
    exp = api.export_user_data(db, b.id)
    assert exp["checkouts"] and any(x["paid_by_me"] for x in exp["contributions"])


def test_plan_change_goes_to_vote_when_charter_says_so(client, world, db, monkeypatch):
    g, a, _b, _c, _ = world
    monkeypatch.setattr(prouter, "charter_requires_vote", lambda db, gid: True)
    calls = []

    class Gov:
        @staticmethod
        def propose(db, group_id, proposer_id, action, payload, title):
            calls.append((group_id, action, payload))
            return {"id": "prop1"}

    import agora.modules.governance as govpkg

    monkeypatch.setattr(govpkg, "api", Gov, raising=False)
    import sys

    monkeypatch.setitem(sys.modules, "agora.modules.governance.api", Gov)
    r = client.post(f"/v1/payments/groups/{g.id}/plans", json={"mode": "equal", "monthly_amount_minor": 900}, headers=auth(a))
    assert r.status_code == 202 and r.json()["proposal_id"] == "prop1"
    assert calls[0][1] == "payments_split_plan"
    # apply as governance would after a passed vote
    from agora.modules.payments.handlers import apply_plan_proposal

    out = apply_plan_proposal(db, {"group_id": g.id, "proposer_id": a.id, "payload": calls[0][2]})
    assert out and out["plan_id"]


def test_pool_cover_route(client, world, db):
    g, a, b, _c, out = world
    client.post(f"/v1/payments/groups/{g.id}/plans", json={"mode": "single", "monthly_amount_minor": 700,
                                                         "payer_user_id": b.id}, headers=auth(a))
    client.post(f"/v1/payments/groups/{g.id}/contributions/open?period=2026-12", headers=auth(a))
    cid = client.get(f"/v1/payments/groups/{g.id}/contributions", headers=auth(a)).json()[0]["contribution_id"]
    assert client.post(f"/v1/payments/contributions/{cid}/cover-from-pool", headers=auth(a)).status_code == 400
    pool = client.get("/v1/payments/pool", headers=auth(out)).json()["wallet_id"]
    r = client.post(f"/v1/payments/wallets/{pool}/checkout", json={"amount_minor": 1000}, headers=auth(out))
    assert r.status_code == 200
    _pay(client, r.json()["url"])
    assert client.post(f"/v1/payments/contributions/{cid}/cover-from-pool", headers=auth(b)).status_code == 403
    r = client.post(f"/v1/payments/contributions/{cid}/cover-from-pool", headers=auth(a))
    assert r.status_code == 200 and r.json()["paid_by"] == "pool"
    db.expire_all()
    assert db.query(EventLog).filter(EventLog.type == "payments.topup_paid").count() == 1
