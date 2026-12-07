"""External services behind small client interfaces: Zenodo, ORCID, DOI registration (Crossref), integrity screens.

Defaults are in-memory fakes; nothing here touches the network unless real adapters are explicitly
configured (`AGORA_PUBLISHING_REAL=1` plus tokens), and even then Zenodo defaults to the SANDBOX base URL.
Real adapters take an injectable `httpx.BaseTransport`; tests never call them over the network.

VERIFICATION STATUS: no live API was ever called (no accounts). The adapters are contract-tested in
`tests/publishing/test_clients_contract.py` against request/response fixtures written from the public API docs
(Zenodo deposit REST API, ORCID Member API v3.0, Crossref HTTPS deposit), and the Crossref XML is validated against
the official 5.3.1 XSD. Treat every adapter as UNVERIFIED LIVE until a sandbox account exercises it.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from typing import Any, Protocol

ZENODO_SANDBOX = "https://sandbox.zenodo.org/api"
CROSSREF_TEST = "https://test.crossref.org/servlet/deposit"
ORCID_SANDBOX = "https://api.sandbox.orcid.org"
TEST_PREFIX = "10.5555"  # Crossref's documented test prefix; never a real registrant


class ZenodoClient(Protocol):
    def create_deposition(self) -> dict[str, Any]: ...  # {"id", "bucket"}
    def upload(self, deposition: dict[str, Any], filename: str, data: bytes) -> None: ...
    def set_metadata(self, deposition: dict[str, Any], metadata: dict[str, Any]) -> None: ...
    def publish(self, deposition: dict[str, Any]) -> dict[str, Any]: ...  # {"id", "doi"}


class OrcidClient(Protocol):
    def add_work(self, orcid: str, work: dict[str, Any]) -> str: ...  # returns put-code
    def add_peer_review(self, orcid: str, review: dict[str, Any]) -> str: ...


class DoiClient(Protocol):
    def register(self, kind: str, metadata: dict[str, Any]) -> dict[str, Any]:
        """kind: preprint | review | article. Returns {"doi", "status", "batch_id"?}."""
        ...


class IntegrityScreen(Protocol):
    """Interface only (Crossref Similarity Check / iThenticate, paper-mill and AI-text screening)."""

    def similarity_check(self, text: str) -> dict[str, Any]: ...
    def paper_mill_screen(self, text: str) -> dict[str, Any]: ...


@dataclass
class FakeZenodo:
    depositions: dict[int, dict[str, Any]] = field(default_factory=dict)
    _ids: Any = field(default_factory=lambda: itertools.count(1000))

    def create_deposition(self):
        i = next(self._ids)
        self.depositions[i] = {"files": {}, "metadata": None, "published": False}
        return {"id": i, "bucket": f"fake://bucket/{i}"}

    def upload(self, deposition, filename, data):
        self.depositions[deposition["id"]]["files"][filename] = data

    def set_metadata(self, deposition, metadata):
        self.depositions[deposition["id"]]["metadata"] = metadata

    def publish(self, deposition):
        d = self.depositions[deposition["id"]]
        d["published"] = True
        return {"id": deposition["id"], "doi": f"10.5072/zenodo.{deposition['id']}"}  # 10.5072 = Zenodo sandbox prefix


@dataclass
class FakeOrcid:
    works: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    reviews: list[tuple[str, dict[str, Any]]] = field(default_factory=list)

    def add_work(self, orcid, work):
        self.works.append((orcid, work))
        return f"put-{len(self.works)}"

    def add_peer_review(self, orcid, review):
        self.reviews.append((orcid, review))
        return f"rput-{len(self.reviews)}"


@dataclass
class FakeDoi:
    registered: list[dict[str, Any]] = field(default_factory=list)

    def register(self, kind, metadata):
        n = len(self.registered) + 1
        doi = f"{TEST_PREFIX}/agora.{kind}.{n}"
        self.registered.append({"kind": kind, "doi": doi, "metadata": metadata})
        return {"doi": doi, "status": "fake"}


class NotConfiguredScreen:
    def similarity_check(self, text):
        return {"status": "not_configured", "note": "Crossref Similarity Check needs Crossref membership"}

    def paper_mill_screen(self, text):
        return {"status": "not_configured", "note": "no paper-mill / AI-text screening service connected"}


class ClientError(Exception):
    """A remote service refused or failed a call. Carries status and a short, secret-free message."""

    def __init__(self, service: str, status: int, message: str):
        super().__init__(f"{service} error {status}: {message}")
        self.service, self.status, self.message = service, status, message


def _check(service: str, r: Any) -> Any:
    if r.status_code >= 400:
        msg = ""
        try:
            j = r.json()
            msg = str(j.get("message") or j.get("error-description") or j.get("developer-message") or j)[:300]
            if isinstance(j, dict) and j.get("errors"):
                msg += " " + "; ".join(f"{e.get('field')}: {e.get('message')}" for e in j["errors"])[:300]
        except Exception:  # noqa: BLE001
            msg = (r.text or "")[:200]
        raise ClientError(service, r.status_code, msg)
    return r


class HttpZenodo:
    """Zenodo legacy deposit API (docs: developers.zenodo.org). Default base URL is the SANDBOX.

    Flow: POST /deposit/depositions {} -> 201 with `links.bucket`; PUT {bucket}/{filename} (raw body);
    PUT /deposit/depositions/{id} {"metadata": {...}}; POST .../actions/publish -> 202 with `doi`.
    Auth: `Authorization: Bearer <token>`. Contract-tested against recorded fixtures only: UNVERIFIED LIVE.
    """

    def __init__(self, token: str, base_url: str = ZENODO_SANDBOX, transport: Any = None):
        import httpx

        self._c = httpx.Client(base_url=base_url.rstrip("/"), transport=transport, timeout=30,
                               headers={"Authorization": f"Bearer {token}"})

    def create_deposition(self):
        j = _check("zenodo", self._c.post("/deposit/depositions", json={})).json()
        return {"id": j["id"], "bucket": j["links"]["bucket"]}

    def upload(self, deposition, filename, data):
        _check("zenodo", self._c.put(f"{deposition['bucket']}/{filename}", content=data,
                                     headers={"Content-Type": "application/octet-stream"}))

    def set_metadata(self, deposition, metadata):
        _check("zenodo", self._c.put(f"/deposit/depositions/{deposition['id']}", json={"metadata": metadata}))

    def publish(self, deposition):
        j = _check("zenodo", self._c.post(f"/deposit/depositions/{deposition['id']}/actions/publish")).json()
        doi = j.get("doi") or j.get("metadata", {}).get("prereserve_doi", {}).get("doi") or ""
        if not doi:
            raise ClientError("zenodo", 200, "publish response carried no DOI")
        return {"id": j["id"], "doi": doi}


def _ext_id(kind: str, value: str, url: str | None = None, rel: str = "self") -> dict[str, Any]:
    d: dict[str, Any] = {"external-id-type": kind, "external-id-value": value, "external-id-relationship": rel}
    if url:
        d["external-id-url"] = {"value": url}
    return d


def orcid_work_payload(work: dict[str, Any]) -> dict[str, Any]:
    """Agora work dict ({title, type, doi, url}) -> ORCID v3.0 JSON `work` (title, type, external-ids, url)."""
    out: dict[str, Any] = {"title": {"title": {"value": work["title"]}},
                           "type": str(work.get("type", "preprint")).upper().replace("-", "_")}
    if work.get("doi"):
        out["external-ids"] = {"external-id": [_ext_id("doi", work["doi"], f"https://doi.org/{work['doi']}")]}
    if work.get("url"):
        out["url"] = {"value": work["url"]}
    return out


def orcid_review_payload(review: dict[str, Any]) -> dict[str, Any]:
    """Agora review dict -> ORCID v3.0 JSON `peer-review`. `review-group-id` and `convening-organization` are
    REQUIRED by ORCID; real values come from Agora's ORCID membership (docs/NEEDS_HUMAN.md)."""
    return {"reviewer-role": str(review.get("role", "reviewer")).upper(), "review-type": "REVIEW",
            "review-group-id": review.get("group_id", "agora:peer-review"),
            "review-identifiers": {"external-id": [_ext_id("doi", review["doi"], f"https://doi.org/{review['doi']}")]},
            "subject-external-identifier": _ext_id("doi", review.get("reviewed_doi") or "", None, "part-of"),
            "convening-organization": {"name": review.get("organization", "Agora"),
                                       "address": {"city": review.get("city", "Unknown"), "country": review.get("country", "US")}}}


class HttpOrcid:
    """ORCID Member API v3.0 push (docs: info.orcid.org member API): `POST /v3.0/{orcid}/work` or `/peer-review`,
    `Authorization: Bearer <user token with /activities/update>`, `Content-Type: application/vnd.orcid+json`;
    success is 201 with `Location: .../{put-code}`. Needs the author's own OAuth token (their consent).
    Contract-tested against fixtures only: UNVERIFIED LIVE."""

    def __init__(self, token_for: Any, base_url: str = ORCID_SANDBOX, transport: Any = None):
        import httpx

        self._token_for = token_for  # callable orcid -> access token (stored only with user consent)
        self._c = httpx.Client(base_url=base_url.rstrip("/"), transport=transport, timeout=30)

    def _post(self, orcid: str, path: str, body: dict[str, Any]) -> str:
        r = _check("orcid", self._c.post(
            f"/v3.0/{orcid}/{path}", json=body,
            headers={"Authorization": f"Bearer {self._token_for(orcid)}", "Content-Type": "application/vnd.orcid+json",
                     "Accept": "application/vnd.orcid+json"}))
        put = r.headers.get("Location", "").rstrip("/").rsplit("/", 1)[-1]
        if not put:
            raise ClientError("orcid", r.status_code, "no Location header with a put-code")
        return put

    def add_work(self, orcid, work):
        return self._post(orcid, "work", orcid_work_payload(work))

    def add_peer_review(self, orcid, review):
        return self._post(orcid, "peer-review", orcid_review_payload(review))


class CrossrefDoi:
    """Builds Crossref deposit XML (`crossref_xml.py`, XSD-validated in tests) and submits it with the documented
    HTTPS POST: multipart `operation=doMDUpload`, `login_id`, `login_passwd`, file field `fname`. Default URL is
    the TEST endpoint (test.crossref.org). Deposits are queued; the result arrives later by email/report, so the
    status is `submitted`. Needs Crossref membership and a DOI prefix: UNVERIFIED LIVE."""

    def __init__(self, prefix: str, login_id: str, login_passwd: str, depositor: dict[str, str],
                 url: str = CROSSREF_TEST, transport: Any = None):
        import httpx

        self.prefix, self.login_id, self.login_passwd, self.depositor, self.url = prefix, login_id, login_passwd, depositor, url
        self._c = httpx.Client(transport=transport, timeout=60)
        self._n = itertools.count(1)

    def register(self, kind, metadata):
        from . import crossref_xml

        suffix = metadata.get("suffix") or f"agora.{kind}.{next(self._n)}"
        doi = f"{self.prefix}/{suffix}"
        xml = crossref_xml.build(kind, doi, metadata, self.depositor)
        r = _check("crossref", self._c.post(
            self.url, data={"operation": "doMDUpload", "login_id": self.login_id, "login_passwd": self.login_passwd},
            files={"fname": ("deposit.xml", xml.encode(), "application/xml")}))
        if "FAILURE" in r.text.upper():
            raise ClientError("crossref", r.status_code, r.text[:200])
        return {"doi": doi, "status": "submitted", "batch_id": metadata.get("batch_id")}


_zenodo: ZenodoClient | None = None
_orcid: OrcidClient | None = None
_doi: DoiClient | None = None
_screen: IntegrityScreen | None = None


def set_clients(zenodo: ZenodoClient | None = None, orcid: OrcidClient | None = None,
                doi: DoiClient | None = None, screen: IntegrityScreen | None = None) -> None:
    global _zenodo, _orcid, _doi, _screen
    _zenodo, _orcid, _doi, _screen = zenodo, orcid, doi, screen


def _real() -> bool:
    import os

    return os.environ.get("AGORA_PUBLISHING_REAL", "0") == "1"


def get_zenodo() -> ZenodoClient:
    global _zenodo
    if _zenodo is None:
        import os

        tok = os.environ.get("AGORA_ZENODO_TOKEN", "")
        _zenodo = HttpZenodo(tok, os.environ.get("AGORA_ZENODO_URL", ZENODO_SANDBOX)) if _real() and tok else FakeZenodo()
    return _zenodo


def get_orcid() -> OrcidClient:
    global _orcid
    if _orcid is None:
        _orcid = FakeOrcid()  # real ORCID push needs per-user tokens: see docs/NEEDS_HUMAN.md
    return _orcid


def get_doi() -> DoiClient:
    global _doi
    if _doi is None:
        import os

        pre, login, pw = (os.environ.get(k, "") for k in ("AGORA_CROSSREF_PREFIX", "AGORA_CROSSREF_LOGIN", "AGORA_CROSSREF_PASSWORD"))
        _doi = (CrossrefDoi(pre, login, pw, {"name": "Agora", "email": os.environ.get("AGORA_CROSSREF_EMAIL", "")},
                            os.environ.get("AGORA_CROSSREF_URL", CROSSREF_TEST))
                if _real() and pre and login else FakeDoi())
    return _doi


def get_screen() -> IntegrityScreen:
    global _screen
    if _screen is None:
        _screen = NotConfiguredScreen()
    return _screen
