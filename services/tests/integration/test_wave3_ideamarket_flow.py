"""Wave-3 integration: Idea Market through the HTTP API with the real seal, moderation, matching, profile, referee
and escrow modules (nothing monkeypatched; only the feature flag is switched on)."""
from __future__ import annotations

import hashlib

import pytest

from tests.conftest import auth

P = "/v1/ideamarket"
MARK = "ZEBRA-QUARTZ-7781"
SECRET = f"{MARK}: coat the membrane with a doped perovskite layer and pulse it at 40 Hz."
BODY = {"title": "Cheaper desalination membrane", "teaser": "A coating trick that should halve fouling in RO membranes.",
        "full_text": SECRET, "fields": ["Materials Science", "Chemistry"]}


@pytest.fixture(autouse=True)
def _flag(monkeypatch):
    monkeypatch.setenv("AGORA_FLAG_IDEAMARKET", "1")


def _ok(resp, code: int = 200) -> dict:
    assert resp.status_code == code, resp.text
    return resp.json()


def _safe(resp, code: int = 200):
    """A response somebody other than the owner (or an unsigned builder) sees: never the full text."""
    assert resp.status_code == code, resp.text
    assert MARK not in resp.text and "perovskite" not in resp.text
    return resp.json()


def test_idea_market_happy_path_with_real_seal_and_escrow(client, make_user):
    owner, builder, expert, stranger = (make_user(n) for n in ("Olga", "Bram", "Exa", "Sten"))
    ho, hb, he, hs = auth(owner), auth(builder), auth(expert), auth(stranger)
    sha = hashlib.sha256(SECRET.encode()).hexdigest()

    # post -> really sealed by the seal module
    idea = _ok(client.post(f"{P}/ideas", json=BODY, headers=ho))
    iid, seal_id = idea["id"], idea["seal_id"]
    assert idea["status"] == "sealed" and idea["sha256"] == sha and idea["full_text"] == SECRET
    assert seal_id and not seal_id.startswith("local-sha256:")
    seal = _safe(client.get(f"/v1/seal/{seal_id}", headers=ho))  # hash-only seal: the text never reached seal
    assert seal["sha256"] == sha
    assert seal_id in [s["seal_id"] for s in _ok(client.get("/v1/seal/mine", headers=ho))]
    proof = _safe(client.get(f"/v1/seal/{seal_id}/proof", headers=ho))
    assert proof["seal_id"] == seal_id and proof["sha256"] == sha and proof["chain"]["entry_seq"] is not None
    assert any(p["method"] == "local_chain" for p in proof["proofs"])
    assert _ok(client.post(f"/v1/seal/{seal_id}/verify", json={"sha256": sha}, headers=ho))["matches"] is True
    assert _ok(client.post(f"/v1/seal/{seal_id}/verify", json={"sha256": "0" * 64}, headers=ho))["matches"] is False
    assert _ok(client.post("/v1/seal/verify-bundle", json={"bundle": proof, "sha256": sha}, headers=hs))["ok"] is True
    assert _ok(client.post("/v1/seal/verify-bundle", json={"bundle": proof, "sha256": "0" * 64}, headers=hs))["ok"] is False
    assert client.get(f"/v1/seal/{seal_id}/payload", headers=ho).status_code == 404  # nothing stored at seal
    assert client.get(f"/v1/seal/{seal_id}/proof", headers=hb).status_code == 404  # not the builder's seal

    # teaser card only for everyone else
    listed = _safe(client.get(f"{P}/ideas", headers=hb))
    assert [i["id"] for i in listed["items"]] == [iid] and listed["matching_enabled"] is True
    card = _safe(client.get(f"{P}/ideas/{iid}", headers=hb))
    assert card["full_text"] is None and card["full_text_visible"] is False and card["seal_id"] == seal_id

    # prior art (local client) and an expert score; the expert's field comes from the real profile -> matching chain
    pa = _ok(client.post(f"{P}/ideas/{iid}/prior-art", headers=ho))
    assert 0.0 <= pa["novelty"] <= 1.0 and MARK not in str(pa)
    assert client.post(f"{P}/ideas/{iid}/prior-art", headers=hb).status_code in (403, 404)
    score = {"novelty": 4, "specificity": 5, "feasibility": 3}
    assert client.post(f"{P}/ideas/{iid}/scores", json=score, headers=he).status_code == 403  # no shared field yet
    assert client.post(f"{P}/ideas/{iid}/scores", json=score, headers=ho).status_code in (400, 403)  # not the owner
    _ok(client.patch("/v1/profile/me", json={"fields": ["chemistry"], "bio": "Membrane chemist"}, headers=he))
    scored = _safe(client.post(f"{P}/ideas/{iid}/scores", json=score, headers=he))
    assert scored["scores"]["count"] == 1 and scored["scores"]["novelty"] == 4

    # builder interest -> accept -> both sign
    match = _safe(client.post(f"{P}/ideas/{iid}/interest", json={"pitch": "I run a membrane pilot line"}, headers=hb))
    mid = match["id"]
    assert match["status"] == "proposed" and match["can_read_full_text"] is False and match["overlap_check"] == "skipped"
    assert sha in match["agreement"] and seal_id in match["agreement"]
    assert client.get(f"{P}/matches/{mid}", headers=hs).status_code == 404
    assert client.post(f"{P}/matches/{mid}/sign", headers=hb).status_code == 409  # not accepted yet
    assert client.post(f"{P}/matches/{mid}/accept", headers=hb).status_code in (403, 404)  # only the owner accepts
    assert _safe(client.post(f"{P}/matches/{mid}/accept", headers=ho))["status"] == "accepted"
    assert _safe(client.get(f"{P}/ideas/{iid}", headers=hb))["full_text"] is None
    assert client.post(f"{P}/matches/{mid}/deal", json={"amount_minor": 50_000}, headers=hb).status_code == 409
    half = _safe(client.post(f"{P}/matches/{mid}/sign", headers=hb))
    assert half["status"] == "accepted" and half["builder_signed"] and not half["owner_signed"]
    assert _safe(client.get(f"{P}/ideas/{iid}", headers=hb))["full_text"] is None  # one signature is not enough
    signed = _safe(client.post(f"{P}/matches/{mid}/sign", headers=ho))
    assert signed["status"] == "signed" and signed["can_read_full_text"] is True

    # reveal: the signed builder only
    revealed = _ok(client.get(f"{P}/ideas/{iid}", headers=hb))
    assert revealed["full_text"] == SECRET and revealed["full_text_visible"] is True and revealed["status"] == "matched"
    assert hashlib.sha256(revealed["full_text"].encode()).hexdigest() == proof["sha256"]
    for h in (hs, he):
        other = client.get(f"{P}/ideas/{iid}", headers=h)
        assert MARK not in other.text and (other.status_code == 404 or other.json()["full_text"] is None)
    _safe(client.get(f"{P}/matches/{mid}", headers=hb))  # the match object never carries it
    _safe(client.get(f"{P}/ideas", headers=hb))

    # Deal Card in the real escrow module: builder pays, originator is paid, draft only
    dealt = _safe(client.post(f"{P}/matches/{mid}/deal", json={"amount_minor": 50_000, "currency": "USD"}, headers=hb))
    deal_id = dealt["deal_id"]
    assert deal_id
    assert _safe(client.post(f"{P}/matches/{mid}/deal", json={"amount_minor": 99}, headers=ho))["deal_id"] == deal_id
    deal = _safe(client.get(f"/v1/escrow/deals/{deal_id}", headers=hb))
    assert deal["state"] == "draft" and deal["buyer_id"] == builder.id and deal["seller_id"] == owner.id
    assert deal["total_minor"] == 50_000 and deal["currency"] == "USD" and len(deal["milestones"]) == 1
    assert _safe(client.get(f"/v1/escrow/deals/{deal_id}", headers=ho))["id"] == deal_id
    assert client.get(f"/v1/escrow/deals/{deal_id}", headers=hs).status_code in (403, 404)
    mine = _safe(client.get("/v1/escrow/deals", headers=ho))
    assert [d["id"] for d in mine] == [deal_id]
    card = _safe(client.get(f"/v1/escrow/deals/{deal_id}/card", headers=hb))
    assert sha in str(card)  # the agreement (with the seal hash) is the licence text


def test_agent_never_receives_or_signs(client, make_user):
    owner, bot = make_user("Olga"), make_user("Bot", is_agent=True)
    iid = _ok(client.post(f"{P}/ideas", json=BODY, headers=auth(owner)))["id"]
    assert client.post(f"{P}/ideas", json=BODY, headers=auth(bot)).status_code == 403
    assert _safe(client.get(f"{P}/ideas/{iid}", headers=auth(bot)))["full_text"] is None
    assert client.post(f"{P}/ideas/{iid}/interest", json={"pitch": "x"}, headers=auth(bot)).status_code == 403
    assert client.post(f"{P}/ideas/{iid}/scores", json={"novelty": 1, "specificity": 1, "feasibility": 1},
                       headers=auth(bot)).status_code == 403


def test_blocked_users_cannot_match_or_read(client, make_user):
    owner, blocked, builder = make_user("Olga"), make_user("Blake"), make_user("Bram")
    ho, hx, hb = auth(owner), auth(blocked), auth(builder)
    iid = _ok(client.post(f"{P}/ideas", json=BODY, headers=ho))["id"]
    assert _ok(client.post(f"/v1/moderation/blocks/{blocked.id}", headers=ho), 201)

    # blocked before any match: the idea is gone for them
    assert _safe(client.get(f"{P}/ideas", headers=hx))["items"] == []
    assert client.get(f"{P}/ideas/{iid}", headers=hx).status_code == 404
    assert client.post(f"{P}/ideas/{iid}/interest", json={"pitch": "let me build it"}, headers=hx).status_code == 404
    assert _ok(client.get(f"{P}/matches", headers=hx))["items"] == []
    # and the other direction: the owner cannot become a builder of the blocked user's idea
    theirs = _ok(client.post(f"{P}/ideas", json={**BODY, "title": "Another membrane idea"}, headers=hx))["id"]
    assert client.post(f"{P}/ideas/{theirs}/interest", json={"pitch": "mine"}, headers=ho).status_code == 404

    # a block that lands mid-flow stops accept, sign and reveal
    mid = _safe(client.post(f"{P}/ideas/{iid}/interest", json={"pitch": "pilot line"}, headers=hb))["id"]
    assert _ok(client.post(f"/v1/moderation/blocks/{owner.id}", headers=hb), 201)  # builder blocks owner
    assert client.post(f"{P}/matches/{mid}/accept", headers=ho).status_code in (403, 404, 409)
    assert _ok(client.delete(f"/v1/moderation/blocks/{owner.id}", headers=hb))["removed"]
    assert _safe(client.post(f"{P}/matches/{mid}/accept", headers=ho))["status"] == "accepted"
    assert _ok(client.post(f"/v1/moderation/blocks/{builder.id}", headers=ho), 201)
    assert client.post(f"{P}/matches/{mid}/sign", headers=hb).status_code in (403, 404, 409)
    assert _ok(client.delete(f"/v1/moderation/blocks/{builder.id}", headers=ho))["removed"]
    _safe(client.post(f"{P}/matches/{mid}/sign", headers=hb))
    assert _safe(client.post(f"{P}/matches/{mid}/sign", headers=ho))["status"] == "signed"
    assert _ok(client.get(f"{P}/ideas/{iid}", headers=hb))["full_text"] == SECRET
    assert _ok(client.post(f"/v1/moderation/blocks/{builder.id}", headers=ho), 201)  # block after signing
    after = client.get(f"{P}/ideas/{iid}", headers=hb)
    assert MARK not in after.text and after.status_code in (200, 404)
    assert client.post(f"{P}/matches/{mid}/deal", json={"amount_minor": 1000}, headers=hb).status_code in (403, 404, 409)


def test_moderation_filter_and_flag_off(client, make_user, monkeypatch):
    owner, builder = make_user("Olga"), make_user("Bram")
    bad = client.post(f"{P}/ideas", json={**BODY, "teaser": "Great idea, kill yourself if you disagree."}, headers=auth(owner))
    assert bad.status_code == 400, bad.text
    iid = _ok(client.post(f"{P}/ideas", json=BODY, headers=auth(owner)))["id"]
    monkeypatch.setenv("AGORA_FLAG_IDEAMARKET", "0")
    assert _safe(client.get(f"{P}/ideas", headers=auth(builder)))["matching_enabled"] is False
    assert client.post(f"{P}/ideas/{iid}/interest", json={"pitch": "x"}, headers=auth(builder)).status_code == 404
    assert client.get(f"{P}/matches", headers=auth(builder)).status_code == 404
