"""Second review of the self-service identity claim (H1-H3, M1, L3): verified ownership wins, removals reach matching,
the unverified flag is true unless a verified source matches the signed-in ORCID iD, strict ids on every route, one
shared per-member limiter plus a daily sync cap, and a race-safe "one unverified identity" rule. No network."""
from __future__ import annotations

import httpx
import pytest
from sqlalchemy.exc import IntegrityError

from agora.core import events
from agora.core.models import User
from agora.core.ratelimit import AnonRateLimiter, RedisRateLimiter
from agora.modules.integrations import api, identity, limits, service
from agora.modules.integrations import clients_more as cm
from agora.modules.integrations.clients import OpenAlexClient, OrcidClient
from agora.modules.integrations.models import IntegrationConnection
from agora.modules.matching import fingerprint as fpm
from tests.conftest import auth

X = "0000-0002-1825-0097"  # valid checksum
SIGNED = "0000-0001-2345-6789"
OTHER = "0000-0002-1111-1115"


@pytest.fixture(autouse=True)
def _reset():
    cm.reset_clients()
    limits.reset()
    yield
    cm.reset_clients()
    limits.reset()


def W(i, doi=None, co=(), topic="graph learning", field="Computer Science"):
    return {"external_id": i, "doi": doi, "title": f"Paper {i}", "abstract": "graph neural networks for cells",
            "year": 2020, "topics": [{"name": topic, "field": field}], "coauthor_keys": list(co)}


def fakes():
    oa = cm.FakeClient({X: [W("w1", "10.1/a", ["A9", "A8"])], "A555": [W("c1", "10.1/c", ["A9"])],
                        SIGNED: [W("v1", "10.1/v", ["A7"])], OTHER: [W("o1")]},
                       authors=[{"id": "A555", "display_name": "Famous", "orcid": X, "works_count": 1,
                                 "institution": "", "topics": []}])
    cm.set_client("openalex", oa)
    cm.set_client("orcid", cm.FakeClient({X: [W("w1", "10.1/a")], SIGNED: [W("s1", "10.1/v")]}))
    return oa


def claim(client, u, ident=X):
    return client.post("/v1/integrations/identity/claim", headers=auth(u), json={"consent": True, "identity": ident})


# ------------------------------------------------------------------ H1: verified ownership wins


def test_sign_in_with_orcid_silently_removes_other_members_claims(client, make_user, db):
    fakes()
    a, b = make_user("A"), make_user("B")
    assert claim(client, a).status_code == 200
    assert claim(client, b, "A555").status_code == 200  # the OpenAlex page tied to X
    owner = make_user("Owner", orcid=X)
    removed: list[dict] = []
    events.subscribe("integrations.removed")(lambda d, p: removed.append(p))
    events.publish(db, "user.created", {"user_id": owner.id})
    db.commit()
    for u in (a, b):
        assert service.list_works(db, u.id) == [] and identity.current_claim(db, u.id) is None
    assert {p["user_id"] for p in removed} == {a.id, b.id}
    assert all(set(p) <= {"type", "user_id", "source", "count"} for p in removed)  # nothing about the owner


def test_verified_import_removes_claims_of_the_same_identity(client, make_user, db):
    fakes()
    a = make_user("A")
    assert claim(client, a).status_code == 200
    owner = make_user("Owner", orcid=X)
    r = client.post("/v1/integrations/verified-import", headers=auth(owner), json={"sources": ["openalex"]})
    assert r.status_code == 200, r.text
    assert service.list_works(db, a.id) == [] and identity.current_claim(db, a.id) is None
    assert [w["unverified"] for w in api.works_for(db, owner.id)] == [False]


def test_claim_of_an_owned_identity_looks_normal_but_is_never_used(client, make_user, db):
    """No 409 (that would tell the claimant who is a member); the claimant sees their list as usual, but nothing
    from it leaves integrations: works_for (matching, other modules) leaves it out."""
    fakes()
    owner = make_user("Owner", orcid=X)
    a = make_user("A")
    free = make_user("Free")
    r_owned, r_free = claim(client, a), claim(client, free, OTHER)
    assert r_owned.status_code == r_free.status_code == 200
    assert r_owned.json()["imported"] == r_free.json()["imported"] == 1
    assert set(r_owned.json()["claim"]) == set(r_free.json()["claim"])
    assert [w["title"] for w in client.get("/v1/integrations/works", headers=auth(a)).json()] == ["Paper w1"]
    assert api.works_for(db, a.id) == [] and api.works_for(db, free.id) != []
    assert fpm.get_fingerprint(db, a.id) is None or fpm.get_fingerprint(db, a.id).n_works == 0
    assert owner.id  # the owner never sees anything of this


# ------------------------------------------------------------------ H2: removals reach matching


def _fp_works(db, uid):
    db.expire_all()
    fp = fpm.get_fingerprint(db, uid)
    return None if fp is None else (fp.n_works, list(fp.coauthors or []), list(fp.topics or []))


def test_disconnect_rebuilds_the_fingerprint(client, make_user, db):
    fakes()
    u = make_user("U", orcid=SIGNED)
    h = auth(u)
    assert client.post("/v1/integrations/verified-import", headers=h, json={"sources": ["openalex"]}).status_code == 200
    assert _fp_works(db, u.id)[0] == 1 and "a7" in [k.lower() for k in _fp_works(db, u.id)[1]]
    assert client.delete("/v1/integrations/openalex", headers=h).status_code == 200
    assert _fp_works(db, u.id) in (None, (0, [], []))


def test_account_change_and_claim_removal_publish_removed(client, make_user, db):
    fakes()
    seen: list[dict] = []
    events.subscribe("integrations.removed")(lambda d, p: seen.append(p))
    u = make_user("U")
    service.connect(db, u.id, "openalex", True, X)
    service.sync(db, u.id, "openalex")
    service.connect(db, u.id, "openalex", True, X)  # same account: nothing removed
    assert seen == []
    identity.remove_claim(db, u.id)
    assert seen[-1] == {"type": "integrations.removed", "user_id": u.id, "source": "openalex", "count": 1}
    v = make_user("V", orcid=SIGNED)
    service.connect(db, v.id, "openalex", True, OTHER)
    service.sync(db, v.id, "openalex")
    service.connect(db, v.id, "openalex", True, SIGNED)  # account change deletes the old works
    assert seen[-1]["user_id"] == v.id and seen[-1]["count"] == 1
    api.delete_user_data(db, v.id)
    assert seen[-1]["user_id"] == v.id and seen[-1]["source"] == "*"


# ------------------------------------------------------------------ H3: the flag is true unless proved


@pytest.mark.parametrize("source,account", [("crossref", ""), ("github", "octo"), ("semanticscholar", "12345"),
                                            ("arxiv", "Ada Lovelace"), ("zotero", "4242")])
def test_non_verifiable_sources_are_unverified(db, make_user, source, account):
    cm.set_client(source, cm.FakeClient({"*": [W("z1", "10.1/z")]}))
    u = make_user(orcid=SIGNED).id
    conn = service.connect(db, u, source, True, account)
    service.sync(db, u, source, dois=["10.1/z"])
    assert conn.unverified is True and [w["unverified"] for w in api.works_for(db, u)] == [True]


def test_verified_only_when_source_and_account_match_sign_in(db, make_user):
    fakes()
    u = make_user(orcid=SIGNED).id
    assert service.connect(db, u, "openalex", True, SIGNED).unverified is False
    assert service.connect(db, u, "orcid", True, OTHER).unverified is True


def test_dedup_clears_the_flag_only_with_a_verified_row_and_never_launders_labels(db, make_user):
    fakes()
    cm.set_client("crossref", cm.FakeClient({"*": [W("x1", "10.1/v", ["EVIL"], topic="stolen", field="Stolen")]}))
    u = make_user(orcid=SIGNED).id
    service.connect(db, u, "crossref", True, "")
    service.sync(db, u, "crossref", dois=["10.1/v"])
    assert [w["unverified"] for w in api.works_for(db, u)] == [True]
    service.connect(db, u, "openalex", True, SIGNED)
    service.sync(db, u, "openalex")
    merged = api.works_for(db, u)
    assert len(merged) == 1 and merged[0]["unverified"] is False
    assert merged[0]["coauthor_keys"] == ["A7"] and {t["name"] for t in merged[0]["topics"]} == {"graph learning"}
    assert {"title", "abstract", "doi", "year", "topics", "coauthor_keys"} <= set(merged[0])


def test_two_unverified_rows_stay_unverified(client, make_user, db):
    fakes()
    cm.set_client("crossref", cm.FakeClient({"*": [W("x1", "10.1/a")]}))
    u = make_user()
    service.connect(db, u.id, "crossref", True, "")
    service.sync(db, u.id, "crossref", dois=["10.1/a"])
    assert claim(client, u).status_code == 200
    assert [w["unverified"] for w in api.works_for(db, u.id)] == [True]


# ------------------------------------------------------------------ M1: strict ids, one shared limiter, daily cap


@pytest.mark.parametrize("bad", [f"{X}|0000-0001-2345-6789", f"{X},type:x", "0000-0002-1825-0098", "A1|A2",
                                 "x", "A123,author.id:A9", "https://evil.example/A123"])
def test_openalex_and_orcid_connect_validate_strictly(client, make_user, bad):
    h = auth(make_user())
    for source in ("openalex", "orcid"):
        r = client.post(f"/v1/integrations/{source}/connect", headers=h, json={"consent": True, "account_id": bad})
        assert r.status_code == 422, (source, bad, r.text)


def test_connect_normalises_and_orcid_source_takes_orcid_only(db, make_user):
    u = make_user().id
    assert service.connect(db, u, "openalex", True, f"https://orcid.org/{X}").account_id == X
    with pytest.raises(service.IntegrationError) as e:
        service.connect(db, u, "orcid", True, "A123")
    assert e.value.status == 422


def test_clients_refuse_unvalidated_ids_before_any_request():
    seen: list[httpx.Request] = []
    transport = httpx.MockTransport(lambda r: seen.append(r) or httpx.Response(200, json={"results": [], "group": []}))
    for bad in (f"{X}|{SIGNED}", f"{X},x:y", "A1|A2", "../authors", "0000-0002-1825-0098"):
        with pytest.raises(ValueError):
            OpenAlexClient(transport=transport).fetch_works(bad)
        with pytest.raises(ValueError):
            OrcidClient(transport=transport).fetch_works(bad)
    assert seen == []
    OpenAlexClient(transport=transport).fetch_works(X)
    assert seen[0].url.params["filter"] == f"author.orcid:https://orcid.org/{X}"


def test_search_claim_and_sync_share_one_bucket_per_member(client, make_user):
    fakes()
    u = make_user(orcid=SIGNED)
    h = auth(u)
    client.post("/v1/integrations/openalex/connect", headers=h, json={"consent": True})
    for _ in range(limits.PER_MINUTE):
        assert client.get("/v1/integrations/identity/search", headers=h, params={"q": "Ada"}).status_code == 200
    assert client.post("/v1/integrations/openalex/sync", headers=h, json={}).status_code == 429
    assert claim(client, u).status_code == 429
    assert client.post("/v1/integrations/verified-import", headers=h, json={}).status_code == 429
    assert client.get("/v1/integrations/identity/search", headers=auth(make_user()), params={"q": "Ada"}).status_code == 200


def test_sync_is_rate_limited(client, make_user):
    fakes()
    h = auth(make_user(orcid=SIGNED))
    client.post("/v1/integrations/openalex/connect", headers=h, json={"consent": True})
    codes = [client.post("/v1/integrations/openalex/sync", headers=h, json={}).status_code for _ in range(20)]
    assert codes[: limits.PER_MINUTE] == [200] * limits.PER_MINUTE and 429 in codes


def test_daily_sync_cap_per_member(db, make_user, monkeypatch):
    fakes()
    monkeypatch.setattr(limits, "SYNCS_PER_DAY", 3)
    u = make_user(orcid=SIGNED).id
    service.connect(db, u, "openalex", True, SIGNED)
    service.connect(db, u, "orcid", True, SIGNED)
    for source in ("openalex", "orcid", "openalex"):
        service.sync(db, u, source)
    with pytest.raises(service.IntegrationError) as e:
        service.sync(db, u, "orcid")
    assert e.value.status == 429
    service.disconnect(db, u, "orcid")  # disconnecting does not reset the cap
    service.connect(db, u, "orcid", True, SIGNED)
    with pytest.raises(service.IntegrationError):
        service.sync(db, u, "orcid")
    other = make_user().id
    service.connect(db, other, "openalex", True, X)
    assert service.sync(db, other, "openalex") == 1


class _Pipe:
    def __init__(self, store):
        self.store, self.ops = store, []

    def incr(self, k):
        self.ops.append(k)

    def expire(self, k, s):
        pass

    def execute(self):
        out = []
        for k in self.ops:
            self.store[k] = self.store.get(k, 0) + 1
            out.append(self.store[k])
        return out + [True]


class _Redis:
    def __init__(self):
        self.store: dict[str, int] = {}

    def pipeline(self):
        return _Pipe(self.store)


def test_limiter_uses_the_shared_redis_client_with_hashed_keys():
    r = _Redis()
    state = type("S", (), {})()
    state.rate_limits = type("L", (), {"anon": RedisRateLimiter(r, "anon", 120, AnonRateLimiter(120))})()
    lim = limits.limiter(state)
    assert isinstance(lim, RedisRateLimiter) and lim.client is r and lim.per_minute == limits.PER_MINUTE
    limits.check(state, "user-42")
    assert r.store and all("user-42" not in k for k in r.store)
    assert limits.limiter(type("S", (), {})()) is limits.local


# ------------------------------------------------------------------ L3: race-safe one-claim rule


def test_db_allows_one_unverified_identity_connection(db, make_user):
    from agora.core.ids import utcnow

    u = make_user().id
    db.add(IntegrationConnection(user_id=u, source="openalex", account_id="A123", consent_at=utcnow(), unverified=True))
    db.flush()
    db.add(IntegrationConnection(user_id=u, source="orcid", account_id=X, consent_at=utcnow(), unverified=True))
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_lost_race_answers_409(db, make_user, monkeypatch):
    fakes()
    u = make_user().id
    service.connect(db, u, "openalex", True, "A123")
    monkeypatch.setattr(service, "_other_claim", lambda *a, **k: None)  # as if the check ran before the other insert
    with pytest.raises(service.IntegrationError) as e:
        service.connect(db, u, "orcid", True, X)
    assert e.value.status == 409
    assert service.get_connection(db, u, "openalex").account_id == "A123"


def test_one_claim_rule_ignores_non_identity_sources(db, make_user):
    fakes()
    u = make_user().id
    service.connect(db, u, "github", True, "octo")
    service.connect(db, u, "crossref", True, "")
    service.connect(db, u, "openalex", True, "A123")
    assert identity.current_claim(db, u).source == "openalex"
    assert identity.remove_claim(db, u) == 0
    assert service.get_connection(db, u, "github") is not None


# ------------------------------------------------------------------ api additions


def test_openalex_client_factory_and_own_author_keys(db, make_user):
    oa = fakes()
    assert api.openalex_client() is oa
    u = make_user(orcid=SIGNED).id
    service.connect(db, u, "openalex", True, SIGNED)
    cm.set_client("semanticscholar", cm.FakeClient())
    service.connect(db, u, "semanticscholar", True, "98765")
    service.connect(db, u, "github", True, "octo")
    assert api.own_author_keys(db, u) == {SIGNED.lower(), "98765"}
    v = make_user().id
    identity.claim(db, v, "A555")
    assert api.own_author_keys(db, v) == {"a555", X.lower()}  # the claimed page and the ORCID tied to it
    assert db.get(User, v).orcid is None
    assert api.export_user_data(db, v)["connections"][0]["linked_orcid"] == X
