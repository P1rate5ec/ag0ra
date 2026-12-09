"""Phase 0 exit gate: switched-off features are unavailable even to crafted API requests, and their handlers, jobs,
side effects and api.py calls do not run (third-pass N3). Failing before: every one of these routes answered and
every job ran with default settings (third-pass PoC reached securemsg)."""
import functools
from datetime import UTC, datetime

import pytest

from agora.core import events, release, sideeffects
from agora.core.release_gate import FeatureUnavailable
from tests.conftest import auth

OFF_AT_LAUNCH = sorted(set(release.discover_modules()) - release.CORE_FALLBACK)


def all_routes(routes, prefix: str = ""):
    """(full path, route) for every API route, through FastAPI's included-router wrappers."""
    for r in routes:
        ctx = getattr(r, "include_context", None)
        if ctx is not None:
            yield from all_routes(r.original_router.routes, prefix + ctx.prefix)
        elif hasattr(r, "endpoint"):
            yield prefix + r.path, r


@functools.lru_cache(maxsize=1)
def _app_routes() -> tuple:
    from agora.main import create_app

    return tuple(all_routes(create_app().routes))


def _routes_of(module: str) -> list[tuple[str, str]]:
    """Every (method, concrete path) the app mounts for `module`, path parameters filled with "x"."""
    import re

    out = []
    for path, r in _app_routes():
        if release.module_of(getattr(r.endpoint, "__module__", "") or "") != module:
            continue
        concrete = re.sub(r"\{[^}]+\}", "x", path)
        out += [(m, concrete) for m in sorted(getattr(r, "methods", None) or {"GET"}) if m != "HEAD"]
    return out


def _same_as_unknown_route(client, method, path, headers):
    r = client.request(method, path, headers=headers, content=b"{not json")
    ref = client.request(method, "/v1/no-such-module-at-all", headers=headers, content=b"{not json")
    assert (r.status_code, r.json()) == (404, {"detail": "Not Found"}), (method, path, r.status_code, r.text)
    assert (ref.status_code, ref.json()) == (404, {"detail": "Not Found"})
    assert set(r.headers) - {"x-request-id"} == set(ref.headers) - {"x-request-id"}  # nothing tells them apart


@pytest.mark.parametrize("module", OFF_AT_LAUNCH)
def test_every_route_of_an_off_module_answers_a_plain_404(launch, client, make_user, module):
    member = make_user("Member", age_checked=True)
    routes = _routes_of(module)
    assert routes, module
    for method, path in routes:  # crafted: a signed-in member, staff, and no token; malformed body
        _same_as_unknown_route(client, method, path, auth(member))
    method, path = routes[0]
    _same_as_unknown_route(client, method, path, auth(member, "admin"))  # `off` is off for staff too
    _same_as_unknown_route(client, method, path, {})


def test_core_routes_still_answer_under_the_launch_manifest(launch, client, make_user):
    u = make_user("Member", age_checked=True)
    for path in ("/v1/profile/me", "/v1/groups/mine", "/v1/requests/incoming", "/v1/notifications",
                 "/v1/governance/charter-templates", "/v1/search?q=x"):
        r = client.get(path, headers=auth(u))
        assert r.status_code != 404 or r.json() != {"detail": "Not Found"}, path


def test_labs_feature_is_open_to_staff_and_testers_only(launch, client, make_user):
    launch.setenv("AGORA_FEATURE_MISSINGPIECE", "labs")
    member, tester, staff = make_user("M", age_checked=True), make_user("T", age_checked=True), make_user("S")
    launch.setenv("AGORA_RELEASE_COHORT_LABS", tester.id)
    assert client.get("/v1/missingpiece/board", headers=auth(member)).status_code == 404
    assert client.get("/v1/missingpiece/board", headers=auth(tester)).status_code == 200
    assert client.get("/v1/missingpiece/board", headers=auth(staff, "moderator")).status_code == 200
    assert client.get("/v1/missingpiece/board", headers=auth(member, "agora-labs")).status_code == 200
    assert client.get("/v1/missingpiece/board").status_code == 404
    launch.setenv("AGORA_FEATURE_MISSINGPIECE", "ga")
    assert client.get("/v1/missingpiece/board", headers=auth(member)).status_code == 200


def test_money_routes_need_payment_activation_even_when_listed(launch, client, make_user):
    launch.setenv("AGORA_FEATURE_PAYMENTS", "ga")
    u = make_user("Adult")
    assert client.get("/v1/payments/me/wallet", headers=auth(u, "admin")).status_code == 404
    launch.setenv("AGORA_PAYMENTS_ACTIVATED", "1")
    assert client.get("/v1/payments/me/wallet", headers=auth(u)).status_code == 200


def test_features_endpoint_lists_only_what_the_caller_may_use(launch, client, make_user):
    launch.setenv("AGORA_FEATURE_SEAL", "labs")
    launch.setenv("AGORA_FEATURE_VAULT", "alpha")
    m, t = make_user("M"), make_user("T")
    launch.setenv("AGORA_RELEASE_COHORT_ALPHA", t.id)
    anon = client.get("/v1/features").json()
    assert set(anon["modules"]) == release.CORE_FALLBACK and anon["staff"] is False
    assert set(client.get("/v1/features", headers=auth(m)).json()["modules"]) == release.CORE_FALLBACK
    mine = client.get("/v1/features", headers=auth(t)).json()["modules"]
    assert mine["vault"] == "alpha" and "seal" not in mine and "escrow" not in mine
    staff = client.get("/v1/features", headers=auth(m, "admin")).json()
    assert staff["modules"]["seal"] == "labs" and staff["staff"] is True and "escrow" not in staff["modules"]


def test_staff_release_manifest(launch, client, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_RELEASE_SHA", "abc123")
    u = make_user("Admin")
    assert client.get("/v1/admin/release", headers=auth(u)).status_code == 403
    body = client.get("/v1/admin/release", headers=auth(u, "admin")).json()
    assert body["commit_sha"] == "abc123" and body["payments_activated"] is False
    assert set(body["enabled"]) == release.CORE_FALLBACK
    assert body["providers"]["payments_card"] == "fake" and body["providers"]["chat"] in ("fake", "real")
    escrow = next(m for m in body["modules"] if m["name"] == "escrow")
    assert escrow["channel"] == "off" and escrow["money"] and escrow["providers"]["escrow_card"] == "fake"
    assert "payments_card" in body["idle_providers"]
    assert body["known_blockers"]  # from agora/release_blockers.md


def test_every_module_route_lives_under_its_module_prefix(client):
    """The gate maps /v1/<module>/ to a module: a route mounted elsewhere would escape it."""
    seen = 0
    for path, r in all_routes(client.app.routes):
        m = release.module_of(getattr(r.endpoint, "__module__", "") or "")
        if m:
            seen += 1
            assert path == f"/v1/{m}" or path.startswith(f"/v1/{m}/"), (path, m)
    assert seen > 500


# ---- background work -----------------------------------------------------------------------------------------
def _fake_handler(module: str, calls: list):
    def handler(db, payload):
        calls.append(payload["type"])
    handler.__module__ = f"agora.modules.{module}.handlers"
    return handler


def test_event_handlers_of_off_modules_do_not_run(launch, db):
    calls: list = []
    h = _fake_handler("securemsg", calls)
    events.subscribe("release.test_fact")(h)
    events.subscribe("user.deleted")(h)
    try:
        events.publish(db, "release.test_fact", {"x_id": "1"})
        assert calls == []
        assert release.handler_skips["release.test_fact:securemsg"] >= 1
        events.publish(db, "user.deleted", {"user_id": "nobody"})  # lifecycle reaches every table, on or off
        assert calls == ["user.deleted"]
        launch.setenv("AGORA_FEATURE_SECUREMSG", "labs")
        events.publish(db, "release.test_fact", {"x_id": "2"})
        assert calls == ["user.deleted", "release.test_fact"]
    finally:
        events._handlers["release.test_fact"].remove(h)
        events._handlers["user.deleted"].remove(h)


def test_periodic_jobs_of_off_modules_are_not_run(launch):
    from agora import worker
    from agora.jobs import all_jobs

    jobs = [j for j in all_jobs() if j.name in ("escrow.tick", "payments.run_daily", "securemsg.purge_expired",
                                                  "requests.due_ratings")]
    assert len(jobs) == 4
    out = worker.run_pass(datetime(2027, 1, 4, tzinfo=UTC), "w1", jobs, threads=1)
    assert out["escrow.tick"] == out["payments.run_daily"] == out["securemsg.purge_expired"] == "disabled"
    assert out["requests.due_ratings"] == "ok"


def test_side_effects_of_off_modules_are_held_not_run(launch, db):
    from agora.modules.escrow import payout

    rid = sideeffects.enqueue(db, payout.KIND, {"payout_id": "none"})
    out = sideeffects.drain(db)
    row = db.get(sideeffects.SideEffect, rid)
    assert out.get("held") == 1 and row.status == "pending" and row.attempts == 0
    assert row.last_error == "held: module off"


def test_api_calls_into_off_modules_raise_feature_unavailable(launch, db, make_user):
    from agora.modules.escrow import api as escrow_api
    from agora.modules.seal import api as seal_api

    u = make_user("A")
    with pytest.raises(FeatureUnavailable) as exc:
        escrow_api.create_deal(db, u.id, u.id, "t", [])
    assert exc.value.status_code == 403 and exc.value.detail == {"code": "feature_unavailable", "feature": "escrow"}
    assert isinstance(escrow_api.export_user_data(db, u.id), dict)  # data protection stays callable
    escrow_api.delete_user_data(db, u.id)
    with pytest.raises(FeatureUnavailable):
        seal_api.seal_hash(db, u.id, "0" * 64, "test")


def test_governance_does_not_offer_escrow_funding_votes_while_escrow_is_off(launch):
    from agora.modules.governance import service as gov

    assert "escrow_fund" not in gov.registered_actions()
    launch.setenv("AGORA_PAYMENTS_ACTIVATED", "1")
    launch.setenv("AGORA_FEATURE_ESCROW", "labs")
    assert "escrow_fund" in gov.registered_actions()


def test_a_decoy_token_on_an_off_route_still_trips_the_alarm(launch, client, db, make_user, monkeypatch):
    """Regression found while gating: the gate answered 404 before auth, so a honeytoken presented on a switched-off
    feature recorded no hit. The 404 stays; the tripwire check runs on the deny path."""
    from sqlalchemy import select

    from agora.core import auth as core_auth
    from agora.modules.tripwire.models import TripwireHit

    def boom(token):
        raise ValueError("not a valid JWT")

    monkeypatch.setattr(core_auth, "decode_token", boom)
    admin = make_user("Admin", is_admin=True)
    r = client.post("/v1/tripwire/honeytokens", json={"kind": "agent_token", "placement": "fake .env"},
                    headers=auth(admin))
    tok = r.json()["secret"]["token"]
    resp = client.get("/v1/payments/me/wallet", headers={"Authorization": f"Bearer {tok}"})
    assert (resp.status_code, resp.json()) == (404, {"detail": "Not Found"})
    db.expire_all()
    hits = db.execute(select(TripwireHit)).scalars().all()
    assert len(hits) == 1 and hits[0].path == "/v1/payments/me/wallet"
    assert client.get("/v1/securemsg/config", headers={"Authorization": "Bearer garbage"}).status_code == 404
    db.expire_all()
    assert len(db.execute(select(TripwireHit)).scalars().all()) == 1  # ordinary bad tokens record nothing
