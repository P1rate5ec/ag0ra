import pytest
from fastapi import HTTPException

from agora.modules.paperrooms.identifiers import parse_identifier
from agora.modules.paperrooms.links import extract_links


@pytest.mark.parametrize("text,doi,arxiv", [
    ("https://doi.org/10.1038/S41586-020-2649-2", "10.1038/s41586-020-2649-2", None),
    ("doi:10.1000/xyz123.", "10.1000/xyz123", None),
    ("10.1103/PhysRevLett.116.061102", "10.1103/physrevlett.116.061102", None),
    ("https://dx.doi.org/10.1016%2Fj.cell.2020.01.001", "10.1016/j.cell.2020.01.001", None),
    ("https://arxiv.org/abs/1706.03762v5", None, "1706.03762"),
    ("https://arxiv.org/pdf/2301.00001.pdf", None, "2301.00001"),
    ("arXiv:hep-th/9901001", None, "hep-th/9901001"),
    ("https://arxiv.org/abs/math.GT/0309136", None, "math.gt/0309136"),
    ("2301.00001", None, "2301.00001"),
    ("10.48550/arXiv.1706.03762", None, "1706.03762"),
])
def test_parse(text, doi, arxiv):
    pid = parse_identifier(text)
    assert (pid.doi, pid.arxiv_id) == (doi, arxiv)


@pytest.mark.parametrize("bad", ["", "hello world", "https://example.com/x", "10.12/short", "x" * 400])
def test_parse_bad(bad):
    with pytest.raises(HTTPException):
        parse_identifier(bad)


def test_links():
    text = ("Code: https://github.com/foo/bar.git, data (https://zenodo.org/records/123456). "
            "See 10.5281/zenodo.999 and https://osf.io/AbC12/ and https://huggingface.co/datasets/org/ds. "
            "Also https://evil.example/github.com/x/y")
    links = extract_links(text)
    urls = {x["url"] for x in links}
    assert urls == {"https://github.com/foo/bar", "https://zenodo.org/records/123456", "https://zenodo.org/records/999",
                    "https://osf.io/abc12", "https://huggingface.co/datasets/org/ds"}
