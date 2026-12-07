import json

import pytest

from agora.core.events import handlers_for, subscribe
from agora.modules.ideamarket import priorart, service
from agora.modules.ideamarket.models import IdeaReveal
from tests.conftest import auth

SECRET = "ZEBRA-QUARTZ-7781: coat the membrane with a doped perovskite layer and pulse it at 40 Hz."
BODY = {"title": "Cheaper desalination membrane", "teaser": "A coating trick that should halve fouling in RO membranes.",
        "full_text": SECRET, "fields": ["Materials Science", "Chemistry"]}
P = "/v1/ideamarket"


@pytest.fixture(autouse=True)
def _world(monkeypatch):
    monkeypatch.setenv("AGORA_FLAG_IDEAMARKET", "1")
    monkeypatch.setattr(service, "_referee", lambda: None)
    priorart.set_client(None)
    yield
    priorart.set_client(None)


class FakeEscrow:
    def __init__(self):
        self.calls = []

    def create_deal(self, db, created_by, seller_id, title, milestones, **kw):
        self.calls.append({"created_by": created_by, "seller_id": seller_id, "title": title,
                           "milestones": milestones, **kw})
        return {"id": "deal_1", "state": "draft"}


def _idea(client, owner, **over):
    r = client.post(f"{P}/ideas", json={**BODY, **over}, headers=auth(owner))
    assert r.status_code == 200, r.text
    return r.json()


def _no_leak(resp):
    assert resp.status_code == 200, resp.text
    assert "ZEBRA-QUARTZ" not in resp.text
    return resp.json()


def test_create_seals_with_default_terms(client, make_user):
    owner = make_user()
    idea = _idea(client, owner)
    assert idea["status"] == "sealed" and idea["seal_id"] and idea["full_text"] == SECRET
    assert idea["terms"] == {"revenue_share_pct": 5.0, "years": 5, "cap_minor": None, "credit": True, "note": ""}
    assert "not legally protectable" in idea["notice"] and "not legal advice" in idea["notice"]


def test_custom_terms_and_limits(client, make_user):
    owner = make_user()
    idea = _idea(client, owner, terms={"revenue_share_pct": 8, "years": 3, "cap_minor": 5_000_000, "credit": False})
    assert idea["terms"]["revenue_share_pct"] == 8 and idea["terms"]["cap_minor"] == 5_000_000
    assert client.post(f"{P}/ideas", json={**BODY, "terms": {"revenue_share_pct": 60}}, headers=auth(owner)).status_code == 400
    assert client.post(f"{P}/ideas", json={**BODY, "terms": {"years": 0}}, headers=auth(owner)).status_code == 400


@pytest.mark.parametrize("bad", [{"equity_pct": 2}, {"note": "plus 2% equity"}, {"note": "10,000 shares at vesting"},
                                 {"note": "stock options later"}, {"shares": 100}, {"note": "a share of the company"}])
def test_equity_terms_rejected(client, make_user, bad):
    r = client.post(f"{P}/ideas", json={**BODY, "terms": bad}, headers=auth(make_user()))
    assert r.status_code == 400 and "equity" in r.json()["detail"]


def test_revenue_share_wording_is_allowed(client, make_user):
    assert _idea(client, make_user(), terms={"note": "revenue share paid quarterly"})["terms"]["note"]


def test_agent_cannot_create_or_sign(client, make_user):
    owner, bot = make_user(), make_user(is_agent=True)
    assert client.post(f"{P}/ideas", json=BODY, headers=auth(bot)).status_code == 403
    idea = _idea(client, owner)
    assert client.post(f"{P}/ideas/{idea['id']}/interest", json={"pitch": "x"}, headers=auth(bot)).status_code == 403
    builder = make_user()
    m = client.post(f"{P}/ideas/{idea['id']}/interest", json={"pitch": "I can build it"}, headers=auth(builder)).json()
    assert client.post(f"{P}/matches/{m['id']}/sign", headers=auth(bot)).status_code == 403
    assert client.post(f"{P}/matches/{m['id']}/accept", headers=auth(bot)).status_code == 403


def test_scoring_aggregate_and_expert_rule(client, make_user, monkeypatch):
    from agora.modules.matching import api as matching

    owner, e1, e2, outsider = make_user(), make_user(), make_user(), make_user()
    fields = {e1.id: {"chemistry"}, e2.id: {"Materials Science"}, outsider.id: {"History"}}
    monkeypatch.setattr(matching, "fields_of", lambda db, uid: fields.get(uid, set()))
    idea = _idea(client, owner)
    url = f"{P}/ideas/{idea['id']}/scores"
    assert client.post(url, json={"novelty": 5, "specificity": 4, "feasibility": 3}, headers=auth(owner)).status_code == 403
    assert client.post(url, json={"novelty": 5, "specificity": 4, "feasibility": 3}, headers=auth(outsider)).status_code == 403
    assert client.post(url, json={"novelty": 9, "specificity": 4, "feasibility": 3}, headers=auth(e1)).status_code == 422
    client.post(url, json={"novelty": 1, "specificity": 1, "feasibility": 1}, headers=auth(e1))
    client.post(url, json={"novelty": 5, "specificity": 4, "feasibility": 3, "note": "neat"}, headers=auth(e1))  # replaces
    r = client.post(url, json={"novelty": 3, "specificity": 2, "feasibility": 4}, headers=auth(e2))
    assert r.json()["scores"] == {"count": 2, "novelty": 4.0, "specificity": 3.0, "feasibility": 3.5, "overall": 3.5}
    items = _no_leak(client.get(f"{P}/ideas?field=chemistry", headers=auth(outsider)))["items"]
    assert items[0]["scores"]["count"] == 2 and "full_text" not in items[0]
    assert client.get(f"{P}/ideas?field=history", headers=auth(outsider)).json()["items"] == []


def test_prior_art_uses_client_and_only_public_text(client, make_user):
    owner, other = make_user(), make_user()
    idea = _idea(client, owner)
    fake = priorart.FakePriorArtClient([{"title": "RO fouling coating", "text": BODY["title"] + ". " + BODY["teaser"]},
                                        {"title": "Medieval trade routes", "text": "wool and salt across the Alps"}])
    priorart.set_client(fake)
    assert client.post(f"{P}/ideas/{idea['id']}/prior-art", headers=auth(other)).status_code == 404
    r = client.post(f"{P}/ideas/{idea['id']}/prior-art", headers=auth(owner)).json()
    assert 0.0 <= r["novelty"] <= 0.05 and r["similar"][0]["title"] == "RO fouling coating"
    assert all("ZEBRA" not in c for c in fake.calls)
    assert client.get(f"{P}/ideas/{idea['id']}", headers=auth(other)).json()["prior_art"]["novelty"] == r["novelty"]


def test_flag_off_blocks_matching_but_not_teasers(client, make_user, monkeypatch):
    owner, builder = make_user(), make_user()
    idea = _idea(client, owner)
    monkeypatch.setenv("AGORA_FLAG_IDEAMARKET", "0")
    assert _no_leak(client.get(f"{P}/ideas", headers=auth(builder)))["matching_enabled"] is False
    assert _idea(client, owner, title="Second idea")["status"] == "sealed"
    assert client.post(f"{P}/ideas/{idea['id']}/interest", json={"pitch": "x"}, headers=auth(builder)).status_code == 404
    assert client.get(f"{P}/matches?mine=1", headers=auth(builder)).status_code == 404
    for action in ("accept", "sign", "deal"):
        assert client.post(f"{P}/matches/whatever/{action}", headers=auth(builder)).status_code == 404


def test_blocked_builder_cannot_see_or_match(client, make_user, monkeypatch):
    from agora.modules.moderation import api as moderation

    owner, builder = make_user(), make_user()
    idea = _idea(client, owner)
    monkeypatch.setattr(moderation, "is_blocked", lambda db, a, b: {a, b} == {owner.id, builder.id})
    monkeypatch.setattr(moderation, "blocked_ids", lambda db, uid: {owner.id} if uid == builder.id else set())
    assert client.get(f"{P}/ideas", headers=auth(builder)).json()["items"] == []
    assert client.post(f"{P}/ideas/{idea['id']}/interest", json={"pitch": "x"}, headers=auth(builder)).status_code == 404


def test_teaser_goes_through_content_filter(client, make_user, monkeypatch):
    from agora.modules.moderation import api as moderation

    monkeypatch.setattr(moderation, "check_text", lambda text: (False, ["spam"]))
    assert client.post(f"{P}/ideas", json=BODY, headers=auth(make_user())).status_code == 400


def test_happy_path_no_leak_until_both_sign(client, db, make_user, monkeypatch):
    owner, builder, stranger = make_user(), make_user(), make_user()
    escrow = FakeEscrow()
    monkeypatch.setattr(service, "_escrow", lambda: escrow)
    seen = []
    handler = subscribe("ideamarket.agreement_signed")(lambda db, payload: seen.append(payload))
    idea = _idea(client, owner)
    iid = idea["id"]
    hb, ho = auth(builder), auth(owner)

    m = _no_leak(client.post(f"{P}/ideas/{iid}/interest", json={"pitch": "I run a membrane lab"}, headers=hb))
    assert m["status"] == "proposed" and m["overlap_check"] == "skipped" and m["terms"]["revenue_share_pct"] == 5.0
    assert "No equity" in m["agreement"] and "not legally protectable" in m["agreement"]
    mid = m["id"]
    assert client.post(f"{P}/ideas/{iid}/interest", json={"pitch": "again"}, headers=hb).status_code == 409
    assert client.post(f"{P}/ideas/{iid}/interest", json={"pitch": "me"}, headers=ho).status_code == 400

    # strangers: 404 everywhere
    hs = auth(stranger)
    assert client.get(f"{P}/matches/{mid}", headers=hs).status_code == 404
    for action in ("accept", "sign", "decline"):
        assert client.post(f"{P}/matches/{mid}/{action}", headers=hs).status_code == 404
    assert client.post(f"{P}/matches/{mid}/deal", json={"amount_minor": 100}, headers=hs).status_code == 404
    assert client.get(f"{P}/matches?mine=1", headers=hs).json()["items"] == []

    # cannot sign before acceptance; builder cannot accept; deal needs signatures
    assert client.post(f"{P}/matches/{mid}/sign", headers=hb).status_code == 409
    assert client.post(f"{P}/matches/{mid}/accept", headers=hb).status_code == 403
    assert _no_leak(client.post(f"{P}/matches/{mid}/accept", headers=ho))["status"] == "accepted"
    assert client.post(f"{P}/matches/{mid}/deal", json={"amount_minor": 100}, headers=hb).status_code == 409

    def _check_hidden():
        assert _no_leak(client.get(f"{P}/ideas/{iid}", headers=hb))["full_text"] is None
        _no_leak(client.get(f"{P}/ideas", headers=hb))
        _no_leak(client.get(f"{P}/matches?mine=1", headers=hb))
        _no_leak(client.get(f"{P}/matches/{mid}", headers=hb))

    _check_hidden()
    one = _no_leak(client.post(f"{P}/matches/{mid}/sign", headers=hb))  # builder alone: still hidden
    assert one["status"] == "accepted" and one["builder_signed"] and not one["owner_signed"]
    _check_hidden()
    assert seen == [] and db.query(IdeaReveal).count() == 0

    both = _no_leak(client.post(f"{P}/matches/{mid}/sign", headers=ho))
    assert both["status"] == "signed" and both["can_read_full_text"]
    assert len(seen) == 1 and seen[0]["match_id"] == mid and "ZEBRA" not in json.dumps(seen, default=str)
    got = client.get(f"{P}/ideas/{iid}", headers=hb).json()
    assert got["full_text"] == SECRET and got["status"] == "matched"
    db.expire_all()
    assert db.query(IdeaReveal).filter_by(viewer_id=builder.id).count() == 1
    # still hidden from everyone else and from lists
    assert _no_leak(client.get(f"{P}/ideas/{iid}", headers=hs))["full_text"] is None
    _no_leak(client.get(f"{P}/ideas", headers=hb))
    _no_leak(client.get(f"{P}/matches?mine=1", headers=hb))

    assert client.post(f"{P}/matches/{mid}/deal", headers=hb).status_code == 422
    d = _no_leak(client.post(f"{P}/matches/{mid}/deal", json={"amount_minor": 250_000}, headers=hb))
    assert d["deal_id"] == "deal_1"
    call = escrow.calls[0]
    assert call["created_by"] == builder.id and call["buyer_id"] == builder.id and call["seller_id"] == owner.id
    assert call["milestones"][0]["amount_minor"] == 250_000 and "ZEBRA" not in json.dumps(call)
    assert client.post(f"{P}/matches/{mid}/deal", json={"amount_minor": 1}, headers=ho).json()["deal_id"] == "deal_1"
    assert len(escrow.calls) == 1
    assert handler in handlers_for("ideamarket.agreement_signed")


def test_deal_degrades_without_escrow_and_decline(client, make_user, monkeypatch):
    owner, builder, b2 = make_user(), make_user(), make_user()
    monkeypatch.setattr(service, "_escrow", lambda: None)
    iid = _idea(client, owner)["id"]
    m2 = client.post(f"{P}/ideas/{iid}/interest", json={"pitch": "p"}, headers=auth(b2)).json()
    assert client.post(f"{P}/matches/{m2['id']}/decline", headers=auth(owner)).json()["status"] == "declined"
    assert client.post(f"{P}/matches/{m2['id']}/sign", headers=auth(b2)).status_code == 409
    mid = client.post(f"{P}/ideas/{iid}/interest", json={"pitch": "p"}, headers=auth(builder)).json()["id"]
    client.post(f"{P}/matches/{mid}/accept", headers=auth(owner))
    client.post(f"{P}/matches/{mid}/sign", headers=auth(owner))
    client.post(f"{P}/matches/{mid}/sign", headers=auth(builder))
    r = client.post(f"{P}/matches/{mid}/deal", json={"amount_minor": 100}, headers=auth(builder))
    assert r.status_code == 200 and r.json()["deal_id"] is None
    assert client.get(f"{P}/ideas/{iid}", headers=auth(b2)).json()["full_text"] is None


def test_real_escrow_deal_card(client, make_user):
    """Unpatched escrow: the Deal Card is a draft deal with the builder as buyer."""
    owner, builder = make_user(), make_user()
    iid = _idea(client, owner)["id"]
    mid = client.post(f"{P}/ideas/{iid}/interest", json={"pitch": "p"}, headers=auth(builder)).json()["id"]
    client.post(f"{P}/matches/{mid}/accept", headers=auth(owner))
    for u in (owner, builder):
        client.post(f"{P}/matches/{mid}/sign", headers=auth(u))
    r = client.post(f"{P}/matches/{mid}/deal", json={"amount_minor": 10_000}, headers=auth(builder))
    assert r.status_code == 200 and r.json()["deal_id"], r.text
    assert "ZEBRA-QUARTZ" not in r.text


def test_overlap_check_through_referee_keeps_answers_only(client, make_user, monkeypatch):
    class FakeReferee:
        def __init__(self, fail=False):
            self.fail, self.calls = fail, []

        def run_check(self, db, party_a, party_b, questions, secret_a, secret_b, **kw):
            self.calls.append((party_a, party_b, kw))
            if self.fail:
                raise RuntimeError("runner down")
            return {"session_id": "ref_1", "answers": {"q1": "no"}, "attested": True}

    owner, builder, b2 = make_user(), make_user(), make_user()
    ref = FakeReferee()
    monkeypatch.setattr(service, "_referee", lambda: ref)
    iid = _idea(client, owner)["id"]

    def signed_match(b: object) -> str:
        m = client.post(f"{P}/ideas/{iid}/interest", json={"pitch": "p", "existing_work": "probe guess"},
                        headers=auth(b)).json()
        assert m["overlap_check"] == "skipped" and not ref.calls  # never before signing
        mid = m["id"]
        assert client.post(f"{P}/matches/{mid}/overlap", json={"existing_work": "x"},
                           headers=auth(b)).status_code == 409
        assert client.post(f"{P}/matches/{mid}/accept", headers=auth(owner)).status_code == 200
        assert client.post(f"{P}/matches/{mid}/overlap", json={"existing_work": "x"},
                           headers=auth(b)).status_code == 409
        for u in (owner, b):
            assert client.post(f"{P}/matches/{mid}/sign", headers=auth(u)).status_code == 200
        return mid

    mid = signed_match(builder)
    assert not ref.calls
    assert client.post(f"{P}/matches/{mid}/overlap", json={"existing_work": "notes"},
                       headers=auth(owner)).status_code == 403
    m = client.post(f"{P}/matches/{mid}/overlap", json={"existing_work": "my lab notes"}, headers=auth(builder)).json()
    assert m["overlap_check"] == "done" and m["overlap"] == {"q1": "no"}
    assert ref.calls[0][2]["origin"] == "ideamarket" and ref.calls[0][2]["origin_ref"] == mid
    assert client.post(f"{P}/matches/{mid}/overlap", json={"existing_work": "again"},
                       headers=auth(builder)).status_code == 409
    assert b2 is not None
