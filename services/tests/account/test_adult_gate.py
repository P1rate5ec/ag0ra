"""Age gates (the founder 2026-12-06): Agora is open from 13. Member actions need the one-time age check (13+); paid,
payment, escrow, deal, contract and payout actions need 18+. Each gate refuses before anything else happens."""
from __future__ import annotations

from datetime import date

import pytest
from fastapi.routing import APIRoute

from agora.core.auth import require_adult_human, require_member_human
from agora.modules.account.api import (
    ADULT_DETAIL,
    AGE_CHECK_DETAIL,
    is_adult,
    is_member,
    require_adult,
    require_member,
)
from tests.conftest import auth


@pytest.fixture(autouse=True)
def _every_module_on(monkeypatch):
    """The adult/member gates are checked on every module's routes, so every module must be switched on (core.release;
    under the launch manifest the switched-off modules answer 404 before any gate, which tests/release covers)."""
    monkeypatch.setenv("AGORA_FEATURES_ENABLED", "all")
    monkeypatch.setenv("AGORA_PAYMENTS_ACTIVATED", "1")



@pytest.fixture(scope="module")
def gate_client():
    """One app for the ~330 parametrized gate checks below (review finding 11). FastAPI builds every route's
    request state lazily on an app's first request (~0.5 s for this app) and create_app + startup cost ~0.3 s more,
    so a fresh app per case made this folder take 5-7 minutes. The app reads the database through
    `session_factory()` at request time, so each test's fresh database (conftest `_fresh_world`) is still used; the
    IP and anonymous limits are off for this shared client only, since ~330 requests come from one test IP."""
    from fastapi.testclient import TestClient

    from agora.core.config import get_settings
    from agora.main import create_app

    mp = pytest.MonkeyPatch()
    for k, v in {"AGORA_FEATURES_ENABLED": "all", "AGORA_PAYMENTS_ACTIVATED": "1", "AGORA_IP_RATE_LIMIT_PER_MINUTE": "0",
                 "AGORA_ANON_RATE_LIMIT_PER_MINUTE": "0"}.items():
        mp.setenv(k, v)
    get_settings.cache_clear()
    try:
        with TestClient(create_app()) as c:
            yield c
    finally:
        mp.undo()
        get_settings.cache_clear()


FLAGS = ["IDEAMARKET", "LOOKTHENPAY", "BLINDVALIDATION", "GRANTSHELF", "LABREFS", "IFWEVANISH"]

# Adult-only: money, deals, contracts.
MUST_ADULT = {
    ("POST", "/v1/escrow/deals"), ("POST", "/v1/escrow/deals/{deal_id}/fund"), ("POST", "/v1/ideamarket/ideas"),
    ("POST", "/v1/lookthenpay/listings/{listing_id}/purchase"), ("POST", "/v1/settleit/disputes"),
    ("POST", "/v1/handover/offers/{match_id}/accept"), ("POST", "/v1/payments/wallets/{wallet_id}/checkout"),
    ("POST", "/v1/payments/contributions/{contribution_id}/checkout"), ("POST", "/v1/surveys/{survey_id}/publish"),
    ("POST", "/v1/ifwevanish/deposits"),
}
# The routes the review named, and the categories of the brief: they need at least the age check.
MUST_GATE = MUST_ADULT | {
    ("POST", "/v1/requests"), ("POST", "/v1/requests/{request_id}/accept"),
    ("POST", "/v1/groups"), ("POST", "/v1/groups/{group_id}/invites"), ("POST", "/v1/groups/invites/{invite_id}/accept"),
    ("POST", "/v1/groups/{group_id}/join-requests"),
    ("POST", "/v1/feed/posts"), ("POST", "/v1/feed/follow/{user_id}"),
    ("POST", "/v1/overmyshoulder/requests"), ("POST", "/v1/outsideear/requests"),
    ("POST", "/v1/outsideear/conversations/{conv_id}/messages"), ("POST", "/v1/secondopinion/escalations"),
    ("POST", "/v1/escrow/deals"), ("POST", "/v1/escrow/deals/{deal_id}/fund"), ("POST", "/v1/ideamarket/ideas"),
    ("POST", "/v1/lookthenpay/listings/{listing_id}/purchase"), ("POST", "/v1/agents/approvals/{approval_id}/approve"),
    ("POST", "/v1/assists"), ("POST", "/v1/missingpiece/requests"), ("POST", "/v1/settleit/disputes"),
    # review 736d350 round 2 #5
    ("POST", "/v1/paperrooms"), ("POST", "/v1/tickles"), ("POST", "/v1/tickles/{tickle_id}/proposals"),
    ("POST", "/v1/manyhands/studies/{sid}/join"), ("POST", "/v1/manyhands/studies/{sid}/recruit"),
    ("POST", "/v1/publishing/manuscripts/{ms_id}/invitations"), ("POST", "/v1/publishing/invitations/{inv_id}/respond"),
    ("POST", "/v1/secondopinion/escalations/{escalation_id}/claim"), ("POST", "/v1/labrefs/inquiries"),
    ("POST", "/v1/favorloops/loops/{loop_id}/respond"), ("POST", "/v1/coldread/submissions"),
    ("POST", "/v1/datafinder/hits/{hit_id}/request"), ("POST", "/v1/pilotmatch/invites/{invite_id}/accept"),
    ("POST", "/v1/handover/offers/{match_id}/accept"), ("POST", "/v1/proam/requests/{rid}/claim"),
    ("POST", "/v1/feed/posts/{status_id}/discuss"), ("POST", "/v1/feed/groups/{group_id}/share-summary"),
}


def _gated_routes(gates: set) -> list[tuple[str, str]]:
    from agora.main import create_app, load_modules

    load_modules()
    out = []
    routes: list[tuple[str, APIRoute]] = []
    for r in create_app().routes:
        if isinstance(r, APIRoute):
            routes.append(("", r))
        elif hasattr(r, "original_router"):  # FastAPI >= 0.160 keeps included routers as one entry
            routes.extend(("/v1", x) for x in r.original_router.routes if isinstance(x, APIRoute))
    for prefix, r in routes:
        calls = set()
        stack = list(r.dependant.dependencies)
        while stack:
            d = stack.pop()
            calls.add(d.call)
            stack.extend(d.dependencies)
        if calls & gates:
            out.extend((m, prefix + r.path) for m in r.methods)
    return sorted(out)


ADULT_GATES = {require_adult, require_adult_human}
ADULT_ONLY = _gated_routes(ADULT_GATES)
GATED = _gated_routes(ADULT_GATES | {require_member, require_member_human})
MEMBER_ONLY = sorted(set(GATED) - set(ADULT_ONLY))


def test_named_routes_are_gated():
    assert MUST_GATE <= set(GATED), sorted(MUST_GATE - set(GATED))
    assert MUST_ADULT <= set(ADULT_ONLY), sorted(MUST_ADULT - set(ADULT_ONLY))


def test_social_features_are_not_adult_only():
    social = {("POST", "/v1/requests"), ("POST", "/v1/groups"), ("POST", "/v1/feed/posts"), ("POST", "/v1/tickles")}
    assert not social & set(ADULT_ONLY), sorted(social & set(ADULT_ONLY))


@pytest.mark.parametrize("method,path", GATED, ids=[f"{m} {p}" for m, p in GATED])
def test_unchecked_member_is_refused(method, path, gate_client, make_user, monkeypatch):
    client = gate_client
    for f in FLAGS:
        monkeypatch.setenv(f"AGORA_FLAG_{f}", "1")
    kid = make_user("Not checked", adult_confirmed=False)
    url = path.replace("{", "").replace("}", "")  # any id: the gate runs before the route looks anything up
    r = client.request(method, url, json={}, headers=auth(kid))
    assert r.status_code == 403 and r.json()["detail"] == AGE_CHECK_DETAIL, (r.status_code, r.text[:200])


@pytest.mark.parametrize("method,path", ADULT_ONLY, ids=[f"{m} {p}" for m, p in ADULT_ONLY])
def test_teen_is_refused_adult_features(method, path, gate_client, db, make_user, monkeypatch):
    client = gate_client
    for f in FLAGS:
        monkeypatch.setenv(f"AGORA_FLAG_{f}", "1")
    teen = make_user("Teen", adult_confirmed=False)
    teen.age_checked = True
    db.commit()
    url = path.replace("{", "").replace("}", "")
    r = client.request(method, url, json={}, headers=auth(teen))
    assert r.status_code == 403 and r.json()["detail"] == ADULT_DETAIL, (r.status_code, r.text[:200])


@pytest.mark.parametrize("method,path", MEMBER_ONLY, ids=[f"{m} {p}" for m, p in MEMBER_ONLY])
def test_teen_passes_member_gates(method, path, gate_client, db, make_user, monkeypatch):
    client = gate_client
    for f in FLAGS:
        monkeypatch.setenv(f"AGORA_FLAG_{f}", "1")
    teen = make_user("Teen", adult_confirmed=False)
    teen.age_checked = True
    db.commit()
    url = path.replace("{", "").replace("}", "")
    r = client.request(method, url, json={}, headers=auth(teen))
    body = r.json()  # list routes (e.g. GET /v1/byoagent/agents, member tier since third-pass N5) answer a list
    detail = body.get("detail") if isinstance(body, dict) else None
    assert detail not in (AGE_CHECK_DETAIL, ADULT_DETAIL), (r.status_code, r.text[:200])


def test_confirmed_member_passes_the_gate(client, make_user):
    adult, other = make_user("Adult"), make_user("Other")
    r = client.post("/v1/groups", json={"name": "Lab"}, headers=auth(adult))
    assert r.status_code == 201
    r = client.post("/v1/requests", json={"to_user_id": other.id, "note": "Hello, I read your paper on soils."}, headers=auth(adult))
    assert r.status_code != 403, r.text


def test_agents_count_as_adult_only_through_their_owner(db, make_user):
    owner = make_user("Owner")
    minor_owner = make_user("Minor", adult_confirmed=False)
    agent = make_user("Agent", is_agent=True, owner_user_id=owner.id, adult_confirmed=False)
    orphan = make_user("Orphan agent", is_agent=True, owner_user_id=minor_owner.id, adult_confirmed=False)
    assert is_adult(db, owner.id) and is_adult(db, agent.id) and is_member(db, agent.id)
    assert not is_adult(db, minor_owner.id) and not is_adult(db, orphan.id) and not is_member(db, orphan.id)


def test_agent_with_adult_owner_may_create_an_escalation_minor_owner_may_not(client, make_user):
    owner, minor_owner = make_user("Owner"), make_user("Minor", adult_confirmed=False)
    agent = make_user("Agent", is_agent=True, owner_user_id=owner.id, adult_confirmed=False)
    agent2 = make_user("Agent 2", is_agent=True, owner_user_id=minor_owner.id, adult_confirmed=False)
    body = {"question": "Is this regression specified correctly?"}
    assert client.post("/v1/secondopinion/escalations", json=body, headers=auth(agent2)).status_code == 403
    assert client.post("/v1/secondopinion/escalations", json=body, headers=auth(agent)).json().get("detail") != AGE_CHECK_DETAIL


def _birth(years_ago: int) -> str:
    t = date.today()
    return date(t.year - years_ago, t.month, min(t.day, 28)).isoformat()


def test_confirm_age_teen_is_member_not_adult(client, db, make_user):
    u = make_user("Teen", adult_confirmed=False, status="pending")
    r = client.post("/v1/account/confirm-age", json={"birth_date": _birth(15)}, headers=auth(u))
    assert r.status_code == 200 and r.json() == {"age_checked": True, "adult_confirmed": False}
    me = client.get("/v1/account/me", headers=auth(u)).json()
    assert me["age_checked"] and not me["adult_confirmed"] and me["status"] == "active"
    assert "birth" not in str(me)  # the date is never stored or echoed


def test_confirm_age_adult(client, make_user):
    u = make_user("Grown", adult_confirmed=False)
    r = client.post("/v1/account/confirm-age", json={"birth_date": _birth(30)}, headers=auth(u))
    assert r.json() == {"age_checked": True, "adult_confirmed": True}


def test_confirm_age_under_13_refused_and_nothing_recorded(client, db, make_user):
    u = make_user("Child", adult_confirmed=False)
    r = client.post("/v1/account/confirm-age", json={"birth_date": _birth(10)}, headers=auth(u))
    assert r.status_code == 403 and "13" not in r.text and "age" not in r.json()["detail"].lower()
    db.refresh(u)
    assert not u.age_checked and not u.adult_confirmed


def test_confirm_age_rejects_future_date(client, make_user):
    u = make_user("Odd", adult_confirmed=False)
    t = date.today()
    r = client.post("/v1/account/confirm-age", json={"birth_date": date(t.year + 1, 1, 1).isoformat()}, headers=auth(u))
    assert r.status_code == 400
