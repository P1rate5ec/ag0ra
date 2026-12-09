"""OpenAlex dataset builder against an httpx.MockTransport: no network is ever touched."""
from __future__ import annotations

import httpx
import pytest

from agora.modules.matching.evaluation.dataset import temporal_split
from agora.modules.matching.evaluation.openalex import (
    CacheMiss,
    HostBlocked,
    PoliteCachingTransport,
    SliceClient,
    build_openalex_dataset,
)

AUTH = {"A1": "0000-0001", "A2": None, "A3": "0000-0003"}


def _authorship(aid):
    return {"author": {"id": f"https://openalex.org/{aid}",
                       "orcid": f"https://orcid.org/{AUTH[aid]}" if AUTH[aid] else None, "display_name": "Name"}}


def _work(wid, year, authors, words="protein folding model"):
    return {"id": f"https://openalex.org/{wid}", "doi": f"https://doi.org/10.1/{wid}", "title": f"Title {wid}",
            "publication_year": year, "abstract_inverted_index": {w: [i] for i, w in enumerate(words.split())},
            "topics": [{"display_name": "Protein Structure", "field": {"display_name": "Biochemistry"}}],
            "authorships": [_authorship(a) for a in authors], "cited_by_count": 3, "referenced_works": []}


WORKS = [_work("W1", 2018, ["A1", "A2"]), _work("W2", 2019, ["A1"]), _work("W3", 2019, ["A3"]),
         _work("W4", 2017, ["A3", "A2"]), _work("W5", 2022, ["A1", "A3"]), _work("W6", 2017, ["A2"])]


class FakeOpenAlex:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        p = request.url.params
        if request.url.path == "/topics":
            return httpx.Response(200, json={"results": [
                {"id": "https://openalex.org/T10", "display_name": "Protein Structure",
                 "field": {"display_name": "Biochemistry"}}]})
        flt = p.get("filter", "")
        if flt.startswith("primary_topic.id:T10"):
            return httpx.Response(200, json={"results": WORKS, "meta": {"next_cursor": None}})
        if flt.startswith("author.id:"):
            aid = flt.split(":", 1)[1]
            mine = [w for w in WORKS if any(a["author"]["id"].endswith("/" + aid) for a in w["authorships"])]
            return httpx.Response(200, json={"results": mine, "meta": {"next_cursor": None}})
        return httpx.Response(404, json={})


def _client(tmp_path, fake, **kw):
    t = PoliteCachingTransport(tmp_path / "cache", inner=httpx.MockTransport(fake), min_interval=0.0,
                               sleep=lambda s: None, **kw)
    return SliceClient(transport=t), t


def test_build_dataset_from_slice_and_cache_second_run(tmp_path, monkeypatch):
    monkeypatch.setenv("AGORA_INTEGRATIONS_CONTACT_EMAIL", "ops@lab-domain.org")
    monkeypatch.setenv("AGORA_INTEGRATIONS_OPENALEX_API_KEY", "k-secret")
    fake = FakeOpenAlex()
    client, t = _client(tmp_path, fake)
    ds = build_openalex_dataset(client, ["protein"], (2016, 2023), n_authors=10, min_slice_works=1, log=lambda s: None)
    assert {a.id for a in ds.authors} == {"A1", "A2", "A3"}
    assert t.sent == len(fake.requests) > 0
    a1 = next(a for a in ds.authors if a.id == "A1")
    assert a1.keys == frozenset({"A1", "0000-0001"})
    w5 = next(w for w in a1.works if w["id"] == "W5")
    assert w5["coauthor_keys"] == ["0000-0001", "0000-0003"] and w5["abstract"] == "protein folding model"
    assert set(w5) == {"id", "doi", "title", "abstract", "year", "topics", "coauthor_keys"}  # no names, no urls
    assert ds.meta["source"] == "openalex" and ds.meta["synthetic"] is False and ds.meta["cutoff_hint"] == 2022
    # Contact and key go out on every request but are never written to the cache.
    assert all(r.url.params.get("mailto") == "ops@lab-domain.org" for r in fake.requests)
    assert all(r.url.params.get("api_key") == "k-secret" for r in fake.requests)
    cached = "".join(p.read_text() for p in (tmp_path / "cache").rglob("*.json"))
    assert "k-secret" not in cached and "ops@lab-domain.org" not in cached
    # Second run: answered from disk, offline, nothing sent.
    fake2 = FakeOpenAlex()
    client2, t2 = _client(tmp_path, fake2, offline=True)
    ds2 = build_openalex_dataset(client2, ["protein"], (2016, 2023), n_authors=10, min_slice_works=1,
                                 log=lambda s: None)
    assert fake2.requests == [] and t2.sent == 0 and t2.cache_hits > 0
    assert [a.id for a in ds2.authors] == [a.id for a in ds.authors]
    # The split understands the ORCID keys the integrations client writes: A1 and A3 first co-write in 2022.
    sp = temporal_split(ds, cutoff=2022, min_pre_works=1)
    assert sp.positives["A1"] == {"A3"} and sp.prior["A1"] == {"A2"}


def test_offline_cache_miss_raises(tmp_path):
    client, _ = _client(tmp_path, FakeOpenAlex(), offline=True)
    with pytest.raises(CacheMiss):
        client.get_json("/topics", search="x")


def test_proxy_refusal_and_403_stop_without_retry(tmp_path):
    def refuse(request):
        raise httpx.ProxyError("CONNECT tunnel failed, response 403")

    client, t = _client(tmp_path, refuse)
    with pytest.raises(HostBlocked):
        client.get_json("/topics", search="x")
    assert t.sent == 1
    client, t = _client(tmp_path, lambda r: httpx.Response(403))
    with pytest.raises(HostBlocked):
        client.get_json("/topics", search="y")
    assert t.sent == 1


def test_rate_limit_and_retry_after(tmp_path):
    clock = {"t": 0.0}
    sleeps: list[float] = []

    def sleep(s):
        sleeps.append(s)
        clock["t"] += s

    answers = iter([httpx.Response(429, headers={"retry-after": "1.5"}), httpx.Response(200, json={"results": []}),
                    httpx.Response(200, json={"results": []})])
    t = PoliteCachingTransport(tmp_path / "c", inner=httpx.MockTransport(lambda r: next(answers)),
                               min_interval=0.25, sleep=sleep, clock=lambda: clock["t"])
    client = SliceClient(transport=t)
    client.get_json("/topics", search="a")
    client.get_json("/topics", search="b")
    assert 1.5 in sleeps  # Retry-After honoured
    assert any(abs(x - 0.25) < 1e-9 for x in sleeps)  # spacing between requests
    assert t.sent == 3
    assert all(s > 0 for s in sleeps)
