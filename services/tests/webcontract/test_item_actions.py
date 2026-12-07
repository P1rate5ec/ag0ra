"""Replays every web registry ITEM action (web/src/lib/__tests__/fixtures/registry-actions.json, written by
web/src/lib/__tests__/contract.test.ts) against the real app, the way the web's ActionButton sends it: seed one row the
section's list returns for the member, GET the list, take the first item's `itemKey` (default "id"), fill `{id}` and
send the action. Review 736d350 round 2 finding 7: 12 of 39 actions failed because lists return other keys."""
from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from agora.core import groups
from tests.conftest import auth
from tests.webcontract.test_registry_replay import FLAGS, _connect, _subst

FIXTURE = Path(__file__).resolve().parents[3] / "web/src/lib/__tests__/fixtures/registry-actions.json"
ACTIONS: list[dict[str, Any]] = json.loads(FIXTURE.read_text()) if FIXTURE.exists() else []

# Actions that cannot succeed for the seeded member, by design (status, words in the detail).
EXPECTED_NON_2XX: dict[str, tuple[int, str]] = {}


def _missingpiece_inbox(db, client, w) -> None:
    from agora.modules.missingpiece.models import MPPing, MPRequest

    req = MPRequest(author_id=w["u2"].id, title="Need a stats check", description="", skills=[], visibility="targeted")
    db.add(req)
    db.flush()
    db.add(MPPing(request_id=req.id, user_id=w["me"].id, why="you know R"))


def _team_invite(db, client, w) -> None:
    from agora.modules.missingpiece.models import Opportunity, TeamInvite

    o = Opportunity(poster_id=w["u2"].id, kind="grant", title="ERC Synergy call")
    db.add(o)
    db.flush()
    db.add(TeamInvite(opportunity_id=o.id, group_id=w["g2"].id, inviter_id=w["u2"].id, user_id=w["me"].id))


def _approval(db, client, w) -> None:
    from agora.modules.agents.models import Approval

    db.add(Approval(owner_id=w["me"].id, action="intro_note", payload={"text": "hello", "target_user_id": w["u4"].id}))


def _bot(db, client, w, install: bool) -> None:
    r = client.post("/v1/bots", json={"name": "Citation bot", "handle": "citebot", "kind": "webhook",
                                      "webhook_url": "https://bots.example.org/hook", "public": True},
                    headers=auth(w["u2"]))
    assert r.status_code in (200, 201), r.text
    if install:
        bot_id = r.json().get("id") or r.json().get("bot_id")
        r = client.post(f"/v1/bots/groups/{w['g'].id}", json={"bot_id": bot_id}, headers=auth(w["me"]))
        assert r.status_code in (200, 201), r.text


def _contribution(db, client, w) -> None:
    from agora.modules.payments import splits

    plan = splits.create_plan(db, w["g"].id, w["me"].id, "equal", 3000)
    splits.open_period(db, plan, "2027-01")


def _assist(db, client, w) -> None:
    r = client.post("/v1/assists", json={"receiver_id": w["me"].id,
                                         "text": "Spotted the off-by-one in my pipeline; it unblocked the whole analysis"},
                    headers=auth(w["u2"]))
    assert r.status_code in (200, 201), r.text


def _signed_skill(db, client, w) -> None:
    from agora.modules.signedskills import runner, service
    from tests.signedskills.test_signedskills import Signer

    service_ev = service.expert_evidence
    service.expert_evidence = lambda db_, uid: {"papers": 1, "badges": [], "verified": True}  # type: ignore[assignment]
    w["_restore"].append(lambda: setattr(service, "expert_evidence", service_ev))
    runner.set_runner(runner.FakeSkillRunner())
    w["_restore"].append(lambda: runner.set_runner(None))
    s, me = Signer(), w["me"]
    assert client.put("/v1/signedskills/keys/me", json={"public_key": s.pub}, headers=auth(me)).status_code == 200
    v = client.post("/v1/signedskills/skills", headers=auth(me), json={
        "name": "Lit review", "description": "summarise", "instructions": "Always cite sources.", "tools": [],
        "tests": [{"name": "t1", "input": "summarise X", "expect": {"contains": ["cite"]}}]}).json()
    client.post(f"/v1/signedskills/versions/{v['version_id']}/sign", json={"signature": s.sign(v["sha256"])},
                headers=auth(me))
    client.post(f"/v1/signedskills/versions/{v['version_id']}/test", headers=auth(me))
    r = client.post(f"/v1/signedskills/versions/{v['version_id']}/install",
                    json={"target_kind": "group", "target_id": w["g"].id}, headers=auth(me))
    assert r.status_code == 201, r.text


def _oms_ping(db, client, w) -> str:
    from agora.modules.overmyshoulder import service

    service.upsert_helper(db, w["me"].id, "flow cytometry", ["cytometer"], ["en"], "UTC", [])
    service.set_on_call(db, w["me"].id, 60)
    return service.create_request(db, w["u2"].id, "cytometer", "compensation looks off", "high").id  # pings helpers


def _oms_i_accepted(db, client, w) -> None:
    from agora.modules.overmyshoulder import service

    service.accept(db, _oms_ping(db, client, w), w["me"].id)


def _oms_accepted(db, client, w) -> None:
    """The member's own request, accepted by a helper (so Join video / Mark complete apply)."""
    from agora.modules.overmyshoulder import service

    service.upsert_helper(db, w["u2"].id, "flow cytometry", ["cytometer"], ["en"], "UTC", [])
    service.set_on_call(db, w["u2"].id, 60)
    req = service.create_request(db, w["me"].id, "cytometer", "compensation looks off", "high")
    service.accept(db, req.id, w["u2"].id)


def _dispute(db, client, w, mediator: str, parties: list[str]) -> None:
    """A dispute in mediation with a proposed resolution (the mediator assignment is forced: no mediator pool)."""
    from agora.modules.governance import disputes

    d = disputes.open_dispute(db, parties[0], "contribution", "c1", parties, "credit order", group_id=w["g"].id)
    d.mediator_id, d.status, d.step = mediator, "mediation", 2
    db.flush()
    disputes.propose_resolution(db, d.id, mediator, "alphabetical order")


def _ledger_entry_about_me(db, client, w) -> None:
    r = client.post("/v1/ledger/contributions", headers=auth(w["u2"]), json={
        "group_id": w["g"].id, "subject_id": w["me"].id, "kind": "analysis", "description": "ran the models"})
    assert r.status_code < 300, r.text


def _proposed_agreement(db, client, w) -> None:
    r = client.post("/v1/ledger/agreements", json={"group_id": w["g"].id, "title": "Authorship"}, headers=auth(w["me"]))
    assert r.status_code < 300, r.text
    aid = r.json().get("id") or r.json().get("agreement_id")
    r = client.post(f"/v1/ledger/agreements/{aid}/propose", headers=auth(w["me"]))
    assert r.status_code < 300, r.text


def _plan(db, client, w) -> None:
    from agora.modules.payments import splits

    splits.create_plan(db, w["g"].id, w["me"].id, "equal", 3000)


def _paused_workspace(db, client, w, state: str) -> None:
    from agora.modules.workspaces import service

    r = client.post(f"/v1/workspaces/groups/{w['g'].id}", headers=auth(w["me"]), json=w["_create"])
    assert r.status_code < 300, r.text
    if state:
        service.get_workspace(db, r.json()["id"]).state = state


def _ground_invite(db, client, w) -> None:
    """The other group's admin invites the member's group (so Accept/Cancel are the member's to press)."""
    other = groups.create_group(db, "Lab D", w["u4"].id)
    db.commit()
    r = client.post("/v1/neutralground/sessions", headers=auth(w["u4"]),
                    json={"group_a_id": other.id, "group_b_id": w["g"].id, "purpose": "compare cohorts"})
    assert r.status_code < 300, r.text


def _open_ground(db, client, w) -> None:
    _ground_invite(db, client, w)
    sid = client.get("/v1/neutralground/sessions", headers=auth(w["me"])).json()
    sid = (sid if isinstance(sid, list) else next(v for v in sid.values() if isinstance(v, list)))[0]["session_id"]
    r = client.post(f"/v1/neutralground/sessions/{sid}/accept", json={}, headers=auth(w["me"]))
    assert r.status_code < 300, r.text


# action or section name -> seed (sections with a create form use it when they have no seed here)
SEEDS: dict[str, Callable[..., None]] = {
    "missing-piece / Inbox": _missingpiece_inbox,
    "opportunities / Team invites": _team_invite,
    "agents / Approvals queue": _approval,
    "bots / Installed in this group": lambda db, c, w: _bot(db, c, w, True),
    "bots / Directory": lambda db, c, w: _bot(db, c, w, False),
    "payments / Contributions due": _contribution,
    "assists / Received": _assist,
    "signed-skills / Installed in this group": _signed_skill,
    "over-my-shoulder / Pings for me": _oms_ping,
    "over-my-shoulder / My help requests": _oms_accepted,
    "over-my-shoulder / Pings for me / Join video": _oms_i_accepted,
    "governance / My disputes": lambda db, c, w: _dispute(db, c, w, w["u3"].id, [w["me"].id, w["u2"].id]),
    "governance / My disputes / Add mediation note": lambda db, c, w: _dispute(db, c, w, w["me"].id, [w["u2"].id, w["u3"].id]),
    "ledger / Contributions": _ledger_entry_about_me,
    "ledger / Collaboration agreements / Sign": _proposed_agreement,
    "payments / Split plans": _plan,
    "workspaces / This group's workspaces": lambda db, c, w: _paused_workspace(db, c, w, ""),
    "workspaces / This group's workspaces / Resume": lambda db, c, w: _paused_workspace(db, c, w, "paused"),
    "neutral-ground / Sessions": _ground_invite,
    "neutral-ground / Sessions / Wipe": _open_ground,
}


def make_world(db, make_user, spec: dict[str, Any]) -> tuple[Any, dict[str, str], dict[str, Any]]:
    me, u2, u3, u4 = make_user("Member"), make_user("Second"), make_user("Third"), make_user("Outsider")
    # groups default to humans_only since the security hardening; Lab A allows AI (bots/agents) for these checks
    g = groups.create_group(db, "Lab A", me.id, [u2.id, u3.id], ai_policy="read")
    g2 = groups.create_group(db, "Lab B", me.id, [u2.id])
    g3 = groups.create_group(db, "Lab C", u2.id, [u3.id])  # a group the member is not in
    _connect(db, me.id, u2.id)
    _connect(db, me.id, u3.id)
    db.commit()
    ids = {"$outsider": u4.id, "$othergroup": g3.id, "$group2": g2.id, "$group": g.id, "$user2": u3.id, "$user": u2.id, "$me": me.id}
    world: dict[str, Any] = {"me": me, "u2": u2, "u3": u3, "u4": u4, "g": g, "g2": g2, "g3": g3, "_restore": [],
                             "_create": _subst((spec.get("create") or {}).get("body"), ids)}
    return me, ids, world


def seeded_items(db, client, world, ids, spec: dict[str, Any], seed) -> list[dict[str, Any]] | None:
    """Seed one row (SEEDS entry, else the section's create form), GET the list and return its items as the web reads
    them; None when the section has neither."""
    me = world["me"]
    if seed:
        seed(db, client, world)
        db.commit()
    elif spec.get("create"):
        c = spec["create"]
        r = client.request(c["method"], "/v1" + _subst(c["path"], ids), json=_subst(c["body"], ids), headers=auth(me))
        assert r.status_code < 300, f"seed via the section's create form failed: {r.status_code} {r.text}"
    else:
        return None
    lst = client.get("/v1" + _subst(spec["list"], ids), headers=auth(me))
    assert lst.status_code == 200, lst.text
    data = lst.json()
    if spec.get("itemsKey"):
        v = data.get(spec["itemsKey"])
        return v if isinstance(v, list) else [v] if v else []
    arrays = [v for v in data.values() if isinstance(v, list)] if isinstance(data, dict) else []
    return data if isinstance(data, list) else data.get("items") or (arrays[0] if len(arrays) == 1 else [])


def test_fixture_present():
    assert ACTIONS, f"missing {FIXTURE}; run `npx vitest run -u src/lib/__tests__/contract.test.ts` in web/"


def _shown(action: dict[str, Any], item: dict[str, Any]) -> bool:
    cond = action.get("showIf")
    return not cond or item.get(cond["key"]) in cond["values"]


@pytest.mark.parametrize("action", ACTIONS, ids=[a["name"] for a in ACTIONS])
def test_item_action(action, db, client, make_user, monkeypatch):
    for f in FLAGS:
        monkeypatch.setenv(f"AGORA_FLAG_{f}", "1")
    from agora.core.config import get_settings

    get_settings.cache_clear()
    me, ids, world = make_world(db, make_user, action)
    try:
        items = seeded_items(db, client, world, ids, action, SEEDS.get(action["name"]) or SEEDS.get(action["section"]))
        assert items is not None, f"no seed for section {action['section']!r}: add one to SEEDS"
        assert items, "the list shows nothing after seeding"
        item = items[0]
        key = action["itemKey"]
        assert item.get(key), f"list items have no {key!r} (keys: {sorted(item)}): the button would say 'Missing id'"
        if not _shown(action, item):
            pytest.skip(f"button hidden for this item ({action['showIf']}); state-specific")
        path = "/v1" + _subst(action["path"], ids).replace("{id}", str(item[key]))
        body = _subst(action.get("body"), {**ids, "{id}": str(item[key])}) if action.get("body") is not None else None
        r = client.request(action["method"], path, json=body, headers=auth(me))
        name = action["name"]
        if name in EXPECTED_NON_2XX:
            status, words = EXPECTED_NON_2XX[name]
            assert r.status_code == status and words in r.text.lower(), r.text
        else:
            assert r.status_code < 300, f"{action['method']} {path} -> {r.status_code} {r.text}"
    finally:
        for undo in world["_restore"]:
            undo()
