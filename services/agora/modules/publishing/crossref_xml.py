"""Crossref deposit XML (schema 5.3.1) for preprints, peer reviews and journal articles.

Built with ElementTree so all text is escaped. Structure follows the public Crossref docs from memory
(head/doi_batch_id/depositor, body > posted_content | journal > journal_article, peer_review under
body). Validated against the official Crossref 5.3.1 XSD in `tests/publishing/test_crossref_xsd.py` (schema
files in `tests/publishing/xsd/`; JATS/MathML replaced by local stubs). Not validated by Crossref's servers.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Any

NS = "http://www.crossref.org/schema/5.3.1"
SCHEMA_VERSION = "5.3.1"
REL = "http://www.crossref.org/relations.xsd"
ET.register_namespace("", NS)
ET.register_namespace("rel", REL)


def _sub(parent: ET.Element, tag: str, text: str | None = None, **attrs: str) -> ET.Element:
    el = ET.SubElement(parent, f"{{{NS}}}{tag}", attrs)
    if text is not None:
        el.text = str(text)
    return el


def _contributors(parent: ET.Element, people: list[dict[str, Any]]) -> None:
    c = _sub(parent, "contributors")
    for i, p in enumerate(people):
        pn = _sub(c, "person_name", contributor_role="author", sequence="first" if i == 0 else "additional")
        name = str(p.get("name", "")).strip()
        given, _, family = name.rpartition(" ")
        if given:
            _sub(pn, "given_name", given)
        _sub(pn, "surname", family or name)
        if p.get("orcid"):
            _sub(pn, "ORCID", f"https://orcid.org/{p['orcid']}")


def _date(parent: ET.Element, tag: str, iso: str, media_type: bool = True) -> None:
    y, m, d = (iso[:10].split("-") + ["", ""])[:3]
    el = _sub(parent, tag, **({"media_type": "online"} if media_type else {}))
    _sub(el, "month", m)
    _sub(el, "day", d)
    _sub(el, "year", y)


def _doi_data(parent: ET.Element, doi: str, url: str) -> None:
    dd = _sub(parent, "doi_data")
    _sub(dd, "doi", doi)
    _sub(dd, "resource", url)


def build(kind: str, doi: str, md: dict[str, Any], depositor: dict[str, str]) -> str:
    """kind: preprint | review | article. md: title, url, date (ISO), authors [{name, orcid}], plus per kind
    (review: reviewed_doi, recommendation, signed; article: journal {name, issn}, abstract)."""
    root = ET.Element(f"{{{NS}}}doi_batch", {"version": SCHEMA_VERSION})
    head = _sub(root, "head")
    _sub(head, "doi_batch_id", md.get("batch_id") or doi.replace("/", "-"))
    _sub(head, "timestamp", str(md.get("timestamp", "0")))
    dep = _sub(head, "depositor")
    _sub(dep, "depositor_name", depositor.get("name", ""))
    _sub(dep, "email_address", depositor.get("email", ""))
    _sub(head, "registrant", depositor.get("name", ""))
    body = _sub(root, "body")
    date = md.get("date", "1970-01-01")
    if kind == "preprint":
        pc = _sub(body, "posted_content", type="preprint")
        _contributors(pc, md.get("authors", []))
        _sub(_sub(pc, "titles"), "title", md["title"])
        _date(pc, "posted_date", date)
        _doi_data(pc, doi, md["url"])
    elif kind == "review":
        pr = _sub(body, "peer_review", stage="pre-publication", type="referee-report",
                  **({"recommendation": md["recommendation"]} if md.get("recommendation") else {}))
        if md.get("signed", True) and md.get("authors"):
            _contributors(pr, md["authors"])
        _sub(_sub(pr, "titles"), "title", md["title"])
        _date(pr, "review_date", date, media_type=False)  # XSD: review_date has no media_type
        prog = ET.SubElement(pr, f"{{{REL}}}program")
        item = ET.SubElement(prog, f"{{{REL}}}related_item")
        rel = ET.SubElement(item, f"{{{REL}}}inter_work_relation",
                            {"relationship-type": "isReviewOf", "identifier-type": "doi"})
        rel.text = md.get("reviewed_doi", "")
        _doi_data(pr, doi, md["url"])
    elif kind == "article":
        j = _sub(body, "journal")
        jm = _sub(j, "journal_metadata")
        _sub(jm, "full_title", md["journal"]["name"])
        _sub(jm, "issn", md["journal"].get("issn", "0000-0000"), media_type="electronic")
        ja = _sub(j, "journal_article", publication_type="full_text")
        _sub(_sub(ja, "titles"), "title", md["title"])
        _contributors(ja, md.get("authors", []))
        _date(ja, "publication_date", date)
        _doi_data(ja, doi, md["url"])
    else:
        raise ValueError(f"unknown deposit kind {kind}")
    return ET.tostring(root, encoding="unicode", xml_declaration=False)
