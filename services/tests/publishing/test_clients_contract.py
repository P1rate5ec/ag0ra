"""Contract tests for the Zenodo, ORCID and Crossref adapters.

Fixtures below are written from the public API documentation (Zenodo deposit REST API, ORCID Member API v3.0,
Crossref HTTPS deposit). No live call was ever made: everything here is UNVERIFIED LIVE. They pin what we send
(method, path, headers, body) and how we parse replies and errors.
"""
import json

import httpx
import pytest

from agora.modules.publishing import clients
from agora.modules.publishing.clients import ClientError, CrossrefDoi, HttpOrcid, HttpZenodo


def recorder(replies):
    """MockTransport that records requests and answers from `replies` (list of (status, json|str, headers))."""
    seen: list[httpx.Request] = []
    it = iter(replies)

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        status, body, headers = next(it)
        if isinstance(body, str):
            return httpx.Response(status, text=body, headers=headers)
        return httpx.Response(status, json=body, headers=headers)

    return httpx.MockTransport(handler), seen


BUCKET = "https://sandbox.zenodo.org/api/files/0f1e2d3c-bucket-uuid"
CREATE_201 = {"id": 4242, "links": {"bucket": BUCKET, "html": "https://sandbox.zenodo.org/deposit/4242"}, "metadata": {}}
PUBLISH_202 = {"id": 4242, "doi": "10.5072/zenodo.4242", "state": "done", "submitted": True,
               "metadata": {"doi": "10.5072/zenodo.4242"}}


def test_zenodo_full_flow_requests_and_parsing():
    t, seen = recorder([(201, CREATE_201, {}), (201, {"key": "m.md"}, {}), (200, {"id": 4242}, {}), (202, PUBLISH_202, {})])
    z = HttpZenodo("tok-secret", transport=t)
    dep = z.create_deposition()
    assert dep == {"id": 4242, "bucket": BUCKET}
    z.upload(dep, "manuscript.md", b"# hi")
    z.set_metadata(dep, {"title": "T", "upload_type": "publication"})
    assert z.publish(dep) == {"id": 4242, "doi": "10.5072/zenodo.4242"}
    c, u, m, p = seen
    assert (c.method, str(c.url)) == ("POST", "https://sandbox.zenodo.org/api/deposit/depositions")
    assert json.loads(c.content) == {}
    assert c.headers["authorization"] == "Bearer tok-secret"
    assert (u.method, str(u.url)) == ("PUT", f"{BUCKET}/manuscript.md") and u.content == b"# hi"
    assert (m.method, str(m.url)) == ("PUT", "https://sandbox.zenodo.org/api/deposit/depositions/4242")
    assert json.loads(m.content) == {"metadata": {"title": "T", "upload_type": "publication"}}
    assert (p.method, str(p.url)) == ("POST", "https://sandbox.zenodo.org/api/deposit/depositions/4242/actions/publish")


def test_zenodo_defaults_to_sandbox_and_no_token_in_url():
    t, seen = recorder([(201, CREATE_201, {})])
    HttpZenodo("t", transport=t).create_deposition()
    assert seen[0].url.host == "sandbox.zenodo.org" and "t" not in seen[0].url.query.decode()


def test_zenodo_errors_are_typed_and_secret_free():
    err = {"status": 400, "message": "Validation error.", "errors": [{"field": "metadata.creators", "message": "Missing data"}]}
    t, _ = recorder([(201, CREATE_201, {}), (400, err, {}), (401, {"status": 401, "message": "The server could not verify"}, {}),
                     (202, {"id": 4242}, {})])
    z = HttpZenodo("tok-secret", transport=t)
    dep = z.create_deposition()
    with pytest.raises(ClientError) as e:
        z.set_metadata(dep, {})
    assert e.value.status == 400 and "metadata.creators" in str(e.value) and "tok-secret" not in str(e.value)
    with pytest.raises(ClientError) as e2:
        z.upload(dep, "a", b"x")
    assert e2.value.status == 401
    with pytest.raises(ClientError, match="no DOI"):
        z.publish(dep)


ORCID = "0000-0002-1825-0097"


def test_orcid_work_push_request_and_put_code():
    loc = {"Location": f"https://api.sandbox.orcid.org/v3.0/{ORCID}/work/987654"}
    t, seen = recorder([(201, "", loc)])
    o = HttpOrcid(lambda orcid: f"user-token-{orcid}", transport=t)
    put = o.add_work(ORCID, {"title": "A study", "type": "preprint", "doi": "10.5072/zenodo.4242",
                             "url": "https://doi.org/10.5072/zenodo.4242"})
    assert put == "987654"
    r = seen[0]
    assert (r.method, str(r.url)) == ("POST", f"https://api.sandbox.orcid.org/v3.0/{ORCID}/work")
    assert r.headers["authorization"] == f"Bearer user-token-{ORCID}"
    assert r.headers["content-type"] == "application/vnd.orcid+json"
    body = json.loads(r.content)
    assert body["title"] == {"title": {"value": "A study"}} and body["type"] == "PREPRINT"
    ext = body["external-ids"]["external-id"][0]
    assert ext["external-id-type"] == "doi" and ext["external-id-value"] == "10.5072/zenodo.4242"
    assert ext["external-id-relationship"] == "self"
    assert body["url"] == {"value": "https://doi.org/10.5072/zenodo.4242"}


def test_orcid_peer_review_payload_has_required_parts():
    t, seen = recorder([(201, "", {"Location": f"https://x/v3.0/{ORCID}/peer-review/55"})])
    put = HttpOrcid(lambda o: "t", transport=t).add_peer_review(
        ORCID, {"doi": "10.5555/agora.review.1", "reviewed_doi": "10.5072/zenodo.4242", "role": "reviewer", "anonymous": False})
    assert put == "55" and str(seen[0].url).endswith(f"/v3.0/{ORCID}/peer-review")
    b = json.loads(seen[0].content)
    assert b["reviewer-role"] == "REVIEWER" and b["review-type"] == "REVIEW" and b["review-group-id"]
    assert b["convening-organization"]["address"]["country"]
    assert b["review-identifiers"]["external-id"][0]["external-id-value"] == "10.5555/agora.review.1"


def test_orcid_errors_and_missing_location():
    err = {"response-code": 401, "developer-message": "invalid_token", "error-code": 9017}
    t, _ = recorder([(401, err, {}), (201, "", {})])
    o = HttpOrcid(lambda o: "t", transport=t)
    with pytest.raises(ClientError) as e:
        o.add_work(ORCID, {"title": "x"})
    assert e.value.status == 401 and "invalid_token" in str(e.value)
    with pytest.raises(ClientError, match="put-code"):
        o.add_work(ORCID, {"title": "x"})


def _crossref(replies):
    t, seen = recorder(replies)
    c = CrossrefDoi("10.5555", "agora@role", "pw-secret", {"name": "Agora", "email": "ops@example.org"}, transport=t)
    return c, seen


MD = {"title": "T", "url": "https://agora.local/p/1", "date": "2026-01-02", "authors": [{"name": "Ada Lovelace"}],
      "timestamp": "20260102000000"}


def test_crossref_deposit_multipart_contract():
    c, seen = _crossref([(200, "SUCCESS", {})])
    out = c.register("preprint", {**MD, "suffix": "agora.1"})
    assert out == {"doi": "10.5555/agora.1", "status": "submitted", "batch_id": None}
    r = seen[0]
    assert r.method == "POST" and str(r.url) == "https://test.crossref.org/servlet/deposit"
    assert r.headers["content-type"].startswith("multipart/form-data")
    body = r.content.decode()
    for part in ('name="operation"', "doMDUpload", 'name="login_id"', "agora@role", 'name="login_passwd"',
                 'name="fname"; filename="deposit.xml"', "<doi_batch", "10.5555/agora.1"):
        assert part in body, part
    assert "login_passwd=" not in str(r.url)  # credentials in the form body, never the URL


def test_crossref_errors():
    c, _ = _crossref([(401, "Unauthorized", {}), (200, "FAILURE: bad login", {})])
    with pytest.raises(ClientError) as e:
        c.register("preprint", MD)
    assert e.value.status == 401 and "pw-secret" not in str(e.value)
    with pytest.raises(ClientError, match="FAILURE"):
        c.register("preprint", MD)


def test_defaults_are_fakes_and_sandbox_urls(monkeypatch):
    clients.set_clients()
    monkeypatch.delenv("AGORA_PUBLISHING_REAL", raising=False)
    assert isinstance(clients.get_zenodo(), clients.FakeZenodo)
    assert clients.ZENODO_SANDBOX.startswith("https://sandbox.zenodo.org") and "test.crossref.org" in clients.CROSSREF_TEST
    assert "sandbox.orcid.org" in clients.ORCID_SANDBOX
    clients.set_clients()
