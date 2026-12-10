"""M4 (secrets never surface), M5 (complete histories, pre-cut-off selection) for the OpenAlex builder.
Mock transports only: nothing touches the network."""
from __future__ import annotations

import logging
import traceback

import httpx
import pytest

from agora.modules.integrations.clients import OpenAlexClient
from agora.modules.matching.evaluation import __main__ as cli
from agora.modules.matching.evaluation import oa_http, openalex
from agora.modules.matching.evaluation.dataset import dataset_from_dict, temporal_split
from agora.modules.matching.evaluation.oa_http import (
    HarnessHttpError,
    OpenAlexHttp,
    PoliteCachingTransport,
    fetch_history,
    parse_work,
)

KEY, MAIL = "SECRETKEY123abc", "ops@lab-domain.org"


@pytest.fixture
def creds(monkeypatch):
    monkeypatch.setenv("AGORA_INTEGRATIONS_OPENALEX_API_KEY", KEY)
    monkeypatch.setenv("AGORA_INTEGRATIONS_CONTACT_EMAIL", MAIL)


def _transport(tmp_path, handler):
    return PoliteCachingTransport(tmp_path / "c", inner=httpx.MockTransport(handler), min_interval=0.0,
                                  sleep=lambda s: None)


def _assert_clean(text: str, names: bool = True) -> None:
    assert KEY not in text and MAIL not in text and "lab-domain" not in text
    assert not names or ("api_key" not in text and "mailto" not in text)


def test_key_is_actually_sent_so_the_test_is_meaningful(creds, tmp_path):
    seen: list[httpx.Request] = []

    def ok(req):
        seen.append(req)
        return httpx.Response(200, json={"results": []})

    OpenAlexHttp(transport=_transport(tmp_path, ok)).get_json("/topics", search="x")
    assert seen[0].url.params["api_key"] == KEY and seen[0].url.params["mailto"] == MAIL


def test_400_error_carries_no_secret_and_no_chained_url(creds, tmp_path, capsys, caplog):
    caplog.set_level(logging.DEBUG)
    http = OpenAlexHttp(transport=_transport(tmp_path, lambda r: httpx.Response(400, json={"error": "bad"})))
    with pytest.raises(HarnessHttpError) as ei:
        openalex.build_openalex_dataset(http, ["x"], (2016, 2023), log=lambda s: None)
    exc = ei.value
    tb = "".join(traceback.format_exception(exc))
    _assert_clean(str(exc))
    _assert_clean(tb)
    assert exc.status == 400 and exc.path == "/topics" and "search=x" in exc.query
    assert exc.__cause__ is None and exc.__context__ is None  # nothing that still holds the URL
    out = capsys.readouterr()
    _assert_clean(out.out + out.err + caplog.text, names=False)  # scrubbed log lines may name the param


def test_cli_400_prints_no_secret_anywhere(creds, tmp_path, monkeypatch, capsys, caplog):
    monkeypatch.setattr(openalex, "default_inner_transport", lambda: httpx.MockTransport(lambda r: httpx.Response(400)))
    monkeypatch.setattr(oa_http, "default_inner_transport", lambda: httpx.MockTransport(lambda r: httpx.Response(400)))
    logging.getLogger("httpx").setLevel(logging.INFO)  # as a configured server would; the CLI must quiet it
    caplog.set_level(logging.INFO)
    code = cli.main(["build-dataset", "--cache-dir", str(tmp_path / "c"), "--out", str(tmp_path / "d.json")])
    assert code == 1
    out = capsys.readouterr()
    _assert_clean(out.out + out.err + caplog.text, names=False)
    assert "HTTP 400 on /topics" in out.err
    assert "OpenAlex API key: configured" in out.err  # the printed line is true when a key is being sent


def test_cli_says_no_key_when_none_configured(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("AGORA_INTEGRATIONS_OPENALEX_API_KEY", raising=False)
    monkeypatch.setattr(oa_http, "default_inner_transport", lambda: httpx.MockTransport(lambda r: httpx.Response(400)))
    cli.main(["build-dataset", "--cache-dir", str(tmp_path / "c"), "--out", str(tmp_path / "d.json")])
    assert "none configured" in capsys.readouterr().err


def test_request_errors_and_bad_json_are_wrapped_without_the_url(creds, tmp_path):
    def boom(req):
        raise httpx.ConnectError(f"cannot reach {req.url}")

    with pytest.raises(HarnessHttpError) as ei:
        OpenAlexHttp(transport=_transport(tmp_path, boom)).get_json("/works", filter="f")
    _assert_clean(str(ei.value) + "".join(traceback.format_exception(ei.value)))
    assert "ConnectError" in str(ei.value)
    with pytest.raises(HarnessHttpError, match="not JSON"):
        OpenAlexHttp(transport=_transport(tmp_path / "x", lambda r: httpx.Response(200, text="<html>"))
                     ).get_json("/works")


def test_proxy_refusal_message_has_no_secret(creds, tmp_path):
    def refuse(req):
        raise httpx.ProxyError(f"tunnel to {req.url} failed")

    with pytest.raises(oa_http.HostBlocked) as ei:
        OpenAlexHttp(transport=_transport(tmp_path, refuse)).get_json("/topics")
    _assert_clean(str(ei.value) + "".join(traceback.format_exception(ei.value)))


def test_secrets_not_in_cache_files_and_mailto_flag_overrides(creds, tmp_path):
    seen = []

    def ok(req):
        seen.append(req.url.params.get("mailto"))
        return httpx.Response(200, json={"results": []})

    OpenAlexHttp(transport=_transport(tmp_path, ok), mailto="cli@lab-domain.org").get_json("/topics", search="a")
    assert seen == ["cli@lab-domain.org"]
    cached = "".join(p.read_text() for p in (tmp_path / "c").rglob("*.json"))
    assert KEY not in cached and MAIL not in cached and "lab-domain" not in cached


def test_client_factory_prefers_the_public_one_and_falls_back(monkeypatch):
    from agora.modules.integrations import api as integrations_api

    monkeypatch.delattr(integrations_api, "openalex_client", raising=False)
    assert isinstance(oa_http._client(), OpenAlexClient)  # fallback when the public factory is absent

    sentinel = type("C", (), {"base_url": "https://oa.test"})()
    monkeypatch.setattr(integrations_api, "openalex_client", lambda: sentinel, raising=False)
    assert oa_http._client() is sentinel


def test_builder_runs_where_live_clients_refuse_a_missing_contact(monkeypatch):
    """Found on the test server: production with live imports on and no contact address makes the integrations
    factory raise. The harness only needs the base URL from it, so it must fall back (no contact is sent)."""
    from agora.modules.integrations import api as integrations_api
    from agora.modules.integrations.settings import IntegrationsConfigError

    def refuse():
        raise IntegrationsConfigError("contact address required")

    monkeypatch.setattr(integrations_api, "openalex_client", refuse, raising=False)
    monkeypatch.delenv("AGORA_INTEGRATIONS_CONTACT_EMAIL", raising=False)
    http = OpenAlexHttp(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"ok": r.url.host})))
    assert http.get_json("/topics") == {"ok": "api.openalex.org"}


def test_parse_work_matches_the_integrations_parser():
    r = {"id": "https://openalex.org/W9", "doi": "https://doi.org/10.1/X", "title": "<b>T</b>", "publication_year": 2019,
         "abstract_inverted_index": {"deep": [0], "protein": [1], "folds": [2]},
         "topics": [{"display_name": "P", "field": {"display_name": "Bio"}}, {"display_name": "Q", "domain": {
             "display_name": "Sci"}}],
         "authorships": [{"author": {"id": "https://openalex.org/A1", "orcid": "https://orcid.org/0000-1"}},
                         {"author": {"id": "https://openalex.org/A2"}}]}
    ref = OpenAlexClient()._parse(r)
    got = parse_work(r)
    for k in ("external_id", "doi", "title", "abstract", "year", "topics", "coauthor_keys"):
        assert got[k] == ref[k], k


def _page(ids, nxt, count):
    return {"results": [{"id": f"https://openalex.org/{i}", "publication_year": 2018, "title": i,
                         "authorships": []} for i in ids], "meta": {"next_cursor": nxt, "count": count}}


def _paged(total, per=2):
    """Cursor paging with an API key; without one, OpenAlex refuses cursor paging past page 1 (401, seen on the
    test server 2026-12-09) and only `page=` paging works."""
    ids = [f"W{i}" for i in range(total)]

    def handler(req):
        if "cursor" in req.url.params:
            if "api_key" not in req.url.params and req.url.params["cursor"] != "*":
                return httpx.Response(401, json={"error": "API key required for cursor paging"})
            cur = req.url.params["cursor"]
            start = 0 if cur == "*" else int(cur)
        else:
            start = (int(req.url.params.get("page", "1")) - 1) * per
        chunk = ids[start:start + per]
        nxt = str(start + per) if start + per < total else None
        return httpx.Response(200, json=_page(chunk, nxt, total))

    return handler


def test_history_pages_without_an_api_key_and_with_one(tmp_path, monkeypatch):
    monkeypatch.delenv("AGORA_INTEGRATIONS_OPENALEX_API_KEY", raising=False)
    h = fetch_history(OpenAlexHttp(transport=_transport(tmp_path / "a", _paged(9))), "A1", hard_limit=100, per_page=2)
    assert h.complete and h.n_fetched == 9 and len({w["external_id"] for w in h.works}) == 9
    monkeypatch.setenv("AGORA_INTEGRATIONS_OPENALEX_API_KEY", KEY)
    h = fetch_history(OpenAlexHttp(transport=_transport(tmp_path / "b", _paged(9))), "A1", hard_limit=100, per_page=2)
    assert h.complete and h.n_fetched == 9


def test_seed_selection_pages_without_an_api_key(tmp_path, monkeypatch):
    monkeypatch.delenv("AGORA_INTEGRATIONS_OPENALEX_API_KEY", raising=False)
    pages: list[str] = []

    def handler(req):
        if req.url.path == "/topics":
            return httpx.Response(200, json={"results": [{"id": "https://openalex.org/T1", "display_name": "T"}]})
        flt = req.url.params.get("filter", "")
        if flt.startswith("primary_topic"):
            if "cursor" in req.url.params and req.url.params["cursor"] != "*":
                return httpx.Response(401, json={})
            page = int(req.url.params.get("page", "1"))
            pages.append(str(page))
            w = {"id": f"https://openalex.org/W{page}", "publication_year": 2018,
                 "authorships": [{"author": {"id": f"https://openalex.org/A{page}"}},
                                 {"author": {"id": "https://openalex.org/A9"}}]}
            return httpx.Response(200, json={"results": [w] * 2 if page < 3 else [w], "meta": {"count": 5}})
        return httpx.Response(200, json={"results": [], "meta": {"count": 0}})

    http = OpenAlexHttp(transport=_transport(tmp_path, handler))
    ds = openalex.build_openalex_dataset(http, ["t"], (2016, 2023), seed_pages=10, log=lambda s: None,
                                         per_page_seed=2)
    assert pages == ["1", "2", "3"] and ds.meta["seed_works"] == 5
    assert next(a.id for a in ds.authors) == "A9"


def test_history_is_complete_beyond_the_integrations_three_page_limit(tmp_path):
    http = OpenAlexHttp(transport=_transport(tmp_path, _paged(9)))
    h = fetch_history(http, "A1", hard_limit=100, per_page=2)  # 5 pages > MAX_PAGES (3)
    assert h.complete and h.n_fetched == 9 and h.n_total == 9 and h.reason == ""


def test_history_over_hard_limit_or_count_mismatch_is_incomplete(tmp_path):
    h = fetch_history(OpenAlexHttp(transport=_transport(tmp_path, _paged(9))), "A1", hard_limit=4, per_page=2)
    assert not h.complete and "hard limit" in h.reason and h.n_fetched == 4 and h.n_total == 9

    def lying(req):
        return httpx.Response(200, json=_page(["W1", "W2"], None, 5))

    h = fetch_history(OpenAlexHttp(transport=_transport(tmp_path / "y", lying)), "A1", per_page=2)
    assert not h.complete and "2 of 5" in h.reason
    with pytest.raises(ValueError):
        fetch_history(OpenAlexHttp(transport=_transport(tmp_path / "z", lying)), "A1,evil")


def test_incomplete_authors_are_excluded_from_queries_and_positives():
    def author(aid, partner, complete, prior_work):
        works = [{"id": f"{aid}-p", "year": 2018, "title": aid, "topics": [], "coauthor_keys": [aid] + (
            [partner] if prior_work else [])},
            {"id": f"{aid}-q", "year": 2019, "title": aid + "2", "topics": [], "coauthor_keys": [aid]}]
        if aid in ("A", "B"):
            works.append({"id": "F", "year": 2022, "title": "f", "topics": [], "coauthor_keys": ["A", "B"]})
        return {"id": aid, "keys": [aid], "works": works, "history_complete": complete}

    # A and B first co-write in 2022. If B's pre-cut-off history is truncated we cannot tell: both are dropped.
    ds = dataset_from_dict({"meta": {}, "authors": [author("A", "B", True, False), author("B", "A", False, False),
                                                    author("C", "A", True, False)]})
    sp = temporal_split(ds, cutoff=2021, min_pre_works=1)
    assert sp.stats["n_authors_excluded_incomplete_history"] == 1 and "B" not in sp.candidates
    assert "A" not in sp.queries and sp.positives == {}
    ds2 = dataset_from_dict({"meta": {}, "authors": [author("A", "B", True, False), author("B", "A", True, False)]})
    assert temporal_split(ds2, cutoff=2021, min_pre_works=1).positives["A"] == {"B"}


def test_authors_are_selected_on_pre_cutoff_years_only(tmp_path):
    seen: list[str] = []

    def handler(req):
        flt = req.url.params.get("filter", "")
        if req.url.path == "/topics":
            return httpx.Response(200, json={"results": [{"id": "https://openalex.org/T1", "display_name": "T"}]})
        seen.append(flt)
        return httpx.Response(200, json={"results": [], "meta": {"next_cursor": None, "count": 0}})

    http = OpenAlexHttp(transport=_transport(tmp_path, handler))
    ds = openalex.build_openalex_dataset(http, ["t"], (2016, 2023), horizon=2, log=lambda s: None)
    assert seen and "publication_year:2016-2021" in seen[0] and "2023" not in seen[0]
    assert ds.meta["selection_years"] == [2016, 2021] and ds.meta["cutoff_hint"] == 2022
    with pytest.raises(ValueError):
        openalex.build_openalex_dataset(http, ["t"], (2022, 2023), horizon=2, log=lambda s: None)


def test_builder_records_completeness_per_author(tmp_path):
    def handler(req):
        flt = req.url.params.get("filter", "")
        if req.url.path == "/topics":
            return httpx.Response(200, json={"results": [{"id": "https://openalex.org/T1", "display_name": "T"}]})
        if flt.startswith("primary_topic"):
            w = {"id": "https://openalex.org/W0", "publication_year": 2018,
                 "authorships": [{"author": {"id": "https://openalex.org/A1"}}]}
            return httpx.Response(200, json={"results": [w, w], "meta": {"next_cursor": None}})
        return _paged(9)(req)

    http = OpenAlexHttp(transport=_transport(tmp_path, handler))
    ds = openalex.build_openalex_dataset(http, ["t"], (2016, 2023), max_works=4, log=lambda s: None)
    a = ds.authors[0]
    assert a.history_complete is False and a.n_works_fetched >= 4 and a.n_works_total == 9
    assert ds.meta["authors_incomplete_history"] == 1
