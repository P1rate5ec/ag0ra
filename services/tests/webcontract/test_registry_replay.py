"""Replays every web registry list and create form (web/src/lib/__tests__/fixtures/registry-requests.json, written by
web/src/lib/__tests__/contract.test.ts) against the real app, so service-level validation (enums checked in
service.py, schema rules, required rows) is covered as well as the OpenAPI shape. Each request gets a fresh world:
a member who admins two groups, two other members of the first group who are connected to the member, and a third
group the member is not in."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agora.core import groups
from tests.conftest import auth

FIXTURE = Path(__file__).resolve().parents[3] / "web/src/lib/__tests__/fixtures/registry-requests.json"
REQUESTS: list[dict[str, Any]] = json.loads(FIXTURE.read_text()) if FIXTURE.exists() else []
FLAGS = ["IFWEVANISH", "LOOKTHENPAY", "BLINDVALIDATION", "CLEANTITLE", "HUMANHAND", "IDEAMARKET", "COOPMODEL",
         "GRANTSHELF", "IP_TITLES", "RULEBOOKS", "JOURNALS", "LABREFS", "FOLKLORE", "OUTSIDE_TESTERS"]

# Requests that cannot return 2xx in a fresh world because a step outside the form comes first. Not contract bugs:
# the body passed validation and the API answered with this status and reason. Name (without " (all fields)") ->
# (status, words in the detail).
EXPECTED_NON_2XX: dict[str, tuple[int, str]] = {
    "POST agents / Personal agent": (403, "turn on AI features"),
    "POST agents / Ask for a draft": (403, "turn on AI features"),
    "POST rosetta / Your report": (403, "Turn on AI features"),  # the report reads the profile with AI: opt-in first
    "POST group-assistant / Ask": (404, "assistant is not enabled"),  # the screen's "Enable assistant" form comes first
    "POST clean-title / Run a check": (404, "title not found"),  # needs an IP title id
    "POST field-verdict / My questions": (403, "practitioners verified"),
    "POST folklore / My statements": (403, "verified insiders"),
    "POST front-desk / My desks": (400, "could not resolve that paper"),  # fake paper resolver knows no DOI in tests
    "POST outside-ear / My requests": (400, "pen name"),
    "POST over-my-shoulder / Go on call": (404, "register as a helper"),  # the "Be a helper" form comes first
    "PUT payments / Split plans [mode=single]": (400, "payer"),  # needs the optional payer input
    "POST payments / Split plans [mode=single]": (400, "payer"),
}


def _connect(db, a: str, b: str) -> None:
    from agora.modules.requests.models import Connection

    x, y = sorted([a, b])
    db.add(Connection(user_a=x, user_b=y))


def _subst(v: Any, ids: dict[str, str]) -> Any:
    if isinstance(v, str):
        for k in sorted(ids, key=len, reverse=True):
            v = v.replace(k, ids[k])
        return v
    if isinstance(v, list):
        return [_subst(x, ids) for x in v]
    if isinstance(v, dict):
        return {k: _subst(x, ids) for k, x in v.items()}
    return v


def test_fixture_present():
    assert REQUESTS, f"missing {FIXTURE}; run `npx vitest run -u src/lib/__tests__/contract.test.ts` in web/"


@pytest.mark.parametrize("req", REQUESTS, ids=[r["name"] for r in REQUESTS])
def test_registry_request(req, db, client, make_user, monkeypatch):
    for f in FLAGS:
        monkeypatch.setenv(f"AGORA_FLAG_{f}", "1")
    from agora.core.config import get_settings

    get_settings.cache_clear()
    me, u2, u3, u4 = make_user("Member"), make_user("Second"), make_user("Third"), make_user("Outsider")
    g = groups.create_group(db, "Lab A", me.id, [u2.id, u3.id], ai_policy="read")
    g2 = groups.create_group(db, "Lab B", me.id, [u2.id])
    g3 = groups.create_group(db, "Lab C", u2.id, [u3.id])  # a group the member is not in
    _connect(db, me.id, u2.id)
    _connect(db, me.id, u3.id)
    db.commit()
    ids = {"$outsider": u4.id, "$othergroup": g3.id, "$group2": g2.id, "$group": g.id, "$user2": u3.id, "$user": u2.id, "$me": me.id}
    path = "/v1" + _subst(req["path"], ids)
    if req["method"] == "GET":
        r = client.get(path, headers=auth(me))
        if req.get("single") and r.status_code == 404 and r.json().get("detail") != "feature not enabled":
            return  # a single record that does not exist yet; the screen shows it as empty
    else:
        r = client.request(req["method"], path, json=_subst(req.get("body", {}), ids), headers=auth(me))
    expected = EXPECTED_NON_2XX.get(req["name"].replace(" (all fields)", ""))
    if expected:
        assert r.status_code == expected[0] and expected[1] in r.text, f"{path} -> {r.status_code} {r.text[:300]}"
        return
    if req.get("option"):  # a select option: only the option itself must be accepted
        detail = r.json().get("detail") if r.status_code in (400, 422) else ""
        text = " ".join(str(e.get("loc")) for e in detail) if isinstance(detail, list) else str(detail or "")
        assert req["option"] not in text.lower(), f"{req['method']} {path} option -> {r.status_code} {r.text[:400]}"
        return
    assert r.status_code < 400, f"{req['method']} {path} -> {r.status_code} {r.text[:400]}"
