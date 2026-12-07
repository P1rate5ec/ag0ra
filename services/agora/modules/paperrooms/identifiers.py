"""Robust DOI / arXiv identifier parsing."""
from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import unquote, urlparse

from agora.core.errors import BadRequest

_NEW_ARXIV = r"\d{4}\.\d{4,5}"
_OLD_ARXIV = r"[a-z]+(?:-[a-z]+)*(?:\.[a-z]{2})?/\d{7}"
_ARXIV_ID = re.compile(rf"^(?P<id>{_NEW_ARXIV}|{_OLD_ARXIV})(?:v\d+)?$", re.IGNORECASE)
_DOI = re.compile(r"(10\.\d{4,9}/[^\s\"<>]+)", re.IGNORECASE)
_ARXIV_HOSTS = {"arxiv.org", "www.arxiv.org", "export.arxiv.org", "alphaxiv.org", "www.alphaxiv.org", "ar5iv.org", "ar5iv.labs.arxiv.org"}
_DOI_HOSTS = {"doi.org", "dx.doi.org", "www.doi.org"}
MAX_LEN = 300


@dataclass(frozen=True)
class PaperId:
    doi: str | None = None
    arxiv_id: str | None = None

    @property
    def key(self) -> str:
        return f"arxiv:{self.arxiv_id}" if self.arxiv_id else f"doi:{self.doi}"


def _clean_doi(raw: str) -> str:
    doi = unquote(raw).strip().rstrip(".,;)]}>'\"")
    return doi.lower()


def _arxiv(raw: str) -> str | None:
    raw = raw.strip().rstrip("/")
    if raw.lower().endswith(".pdf"):
        raw = raw[:-4]
    m = _ARXIV_ID.match(raw)
    return m.group("id").lower() if m else None


def parse_identifier(text: str) -> PaperId:
    """Accepts DOI URLs, bare DOIs, `doi:`/`arXiv:` prefixes, arXiv abs/pdf URLs, old and new arXiv ids."""
    s = (text or "").strip()
    if not s or len(s) > MAX_LEN:
        raise BadRequest("identifier missing or too long")
    s = re.sub(r"^(doi|arxiv)\s*:\s*", lambda m: m.group(1).lower() + ":", s, flags=re.IGNORECASE)
    if s.lower().startswith("arxiv:"):
        aid = _arxiv(s[6:])
        if aid:
            return PaperId(arxiv_id=aid)
        raise BadRequest("not a valid arXiv id")
    if s.lower().startswith("doi:"):
        s = s[4:].strip()
    if re.match(r"^https?://", s, re.IGNORECASE):
        u = urlparse(s)
        host = (u.hostname or "").lower()
        path = unquote(u.path).lstrip("/")
        if host in _ARXIV_HOSTS:
            for prefix in ("abs/", "pdf/", "html/", "format/"):
                if path.startswith(prefix):
                    aid = _arxiv(path[len(prefix):])
                    if aid:
                        return PaperId(arxiv_id=aid)
            raise BadRequest("unrecognised arXiv link")
        if host in _DOI_HOSTS:
            return _from_doi(path)
        m = _DOI.search(unquote(u.path))  # publisher URLs that embed a DOI
        if m:
            return _from_doi(m.group(1))
        raise BadRequest("unsupported link: give a DOI or arXiv link")
    aid = _arxiv(s)
    if aid:
        return PaperId(arxiv_id=aid)
    m = _DOI.search(s)
    if m and s.lower().startswith("10."):
        return _from_doi(m.group(1))
    raise BadRequest("could not recognise a DOI or arXiv id")


def _from_doi(raw: str) -> PaperId:
    doi = _clean_doi(raw)
    if not _DOI.fullmatch(doi) and not re.match(r"^10\.\d{4,9}/\S+$", doi):
        raise BadRequest("invalid DOI")
    m = re.match(r"^10\.48550/arxiv\.(.+)$", doi)  # arXiv-issued DOIs
    if m and _arxiv(m.group(1)):
        return PaperId(arxiv_id=_arxiv(m.group(1)))
    return PaperId(doi=doi)
