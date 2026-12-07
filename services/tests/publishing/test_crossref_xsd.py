"""Crossref deposit XML validated against the official Crossref 5.3.1 XSD (tests/publishing/xsd).

The schema files come from gitlab.com/crossref/schema. JATS and MathML (blocked when fetched) are replaced by
local stubs (stub-*.xsd) that accept free content for `jats:abstract` and `mml:math`; everything else is official.
"""
from pathlib import Path

import pytest

etree = pytest.importorskip("lxml.etree")

from agora.modules.publishing import crossref_xml

XSD = Path(__file__).parent / "xsd" / "crossref5.3.1.xsd"
DEP = {"name": "Agora", "email": "ops@example.org"}
MD = {"title": "A <study> & more", "url": "https://agora.local/p/1", "date": "2026-01-02", "timestamp": "20260102000000",
      "authors": [{"name": "Ada Lovelace", "orcid": "0000-0002-1825-0097"}, {"name": "Mononym"}],
      "reviewed_doi": "10.5555/agora.preprint.1", "recommendation": "accept",
      "journal": {"name": "Agora Open Physics", "issn": "1234-5679"}}


@pytest.fixture(scope="module")
def schema():
    return etree.XMLSchema(etree.parse(str(XSD)))


@pytest.mark.parametrize("kind", ["preprint", "review", "article"])
@pytest.mark.parametrize("variant", [{}, {"signed": False}, {"authors": [{"name": "Solo Author"}]}])
def test_generated_xml_is_schema_valid(schema, kind, variant):
    doc = etree.fromstring(crossref_xml.build(kind, "10.5555/agora.1", {**MD, **variant}, DEP).encode())
    assert schema.validate(doc), [e.message for e in schema.error_log]


def test_schema_rejects_bad_xml(schema):
    bad = crossref_xml.build("preprint", "10.5555/agora.1", MD, DEP).replace("<resource>", "<bogus>").replace("</resource>", "</bogus>")
    assert not schema.validate(etree.fromstring(bad.encode()))
