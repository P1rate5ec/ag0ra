import io

from PIL import Image, ImageDraw

from agora.modules.publishing import integrity_figures as figs
from agora.modules.publishing import integrity_refs as refs
from agora.modules.publishing import integrity_text as text
from tests.conftest import auth

BASE = " ".join(f"word{i % 97} alpha{i % 31} beta{(i * 7) % 53}" for i in range(400))


def test_text_overlap_orders_copy_edit_unrelated():
    words = BASE.split()
    edited = " ".join(w if i % 40 else "changed" for i, w in enumerate(words))
    other = " ".join(f"zeta{i} omega{i * 3}" for i in range(300))
    assert text.compare(BASE, BASE)["contained"] == 1.0
    assert text.compare(BASE, edited)["contained"] > 0.5
    assert text.compare(BASE, other)["contained"] < 0.05
    part = " ".join(words[:300]) + " " + " ".join(other.split()[:200])
    assert 0.3 < text.compare(part, BASE)["contained"] < 0.9  # a copied chunk shows even at low Jaccard


def test_shingles_edge_cases():
    assert text.shingles("") == set() and len(text.shingles("two words")) == 1
    assert text.shingles("Hello, WORLD!") == text.shingles("hello world")


def _img(seed: int = 0, size=(200, 160)) -> Image.Image:
    im = Image.new("RGB", size, (255, 255, 255))
    d = ImageDraw.Draw(im)
    for i in range(6):
        x = (seed * 37 + i * 31) % (size[0] - 40)
        y = (seed * 53 + i * 23) % (size[1] - 40)
        d.rectangle([x, y, x + 30 + i * 4, y + 20 + i * 5], fill=((seed * 40 + i * 50) % 255, 80 * i % 255, 200 - 25 * i))
    return im


def _png(im: Image.Image, fmt="PNG", **kw) -> bytes:
    b = io.BytesIO()
    im.save(b, fmt, **kw)
    return b.getvalue()


def test_phash_robust_to_rescale_and_jpeg_but_not_other_images():
    a = _img(1)
    ha = figs.phash(figs.load(_png(a)))
    assert figs.distance(ha, figs.phash(figs.load(_png(a.resize((100, 80)))))) <= figs.MATCH_BITS
    assert figs.distance(ha, figs.phash(figs.load(_png(a, "JPEG", quality=40)))) <= figs.MATCH_BITS
    assert figs.distance(ha, figs.phash(figs.load(_png(_img(9))))) > figs.MATCH_BITS


def test_bad_image_rejected():
    import pytest

    with pytest.raises(figs.BadImage):
        figs.load(b"not an image")


def test_reference_checks():
    r = refs.check(["Smith J. (2020) Thing. doi:10.1234/abcd.5", "Smith J. 2020 thing https://doi.org/10.1234/ABCD.5",
                    "Bad ref doi:10.12/short", "Lovelace A. Notes on the engine. 1843", "Other X. 2001. Unrelated.",
                    "Lovelace A. and B. 1850. More notes."], ["Ada Lovelace"])
    assert [d["index"] for d in r["duplicates"]] == [1]
    assert [d["index"] for d in r["invalid_dois"]] == [2]
    assert r["self_citations"] == 2 and r["self_citation_ratio"] == round(2 / 6, 3)
    assert set(r["flags"]) == {"invalid_doi", "duplicate_reference", "high_self_citation"}
    assert refs.check([], ["A B"])["status"] == "ok"
    few = refs.check(["Lovelace A. one", "Lovelace A. two"], ["Ada Lovelace"])
    assert "high_self_citation" not in few["flags"]  # too few references to judge


def test_screen_endpoint_and_figures(client, db, posted, make_user):
    h = auth(posted.a1)
    r = client.get(f"/v1/publishing/manuscripts/{posted.mid}/integrity", headers=h)
    assert r.status_code == 200 and r.json()["scope"] == "local" and r.json()["similarity"]["status"] == "ok"
    assert client.get(f"/v1/publishing/manuscripts/{posted.mid}/integrity", headers=auth(make_user("Out"))).status_code == 404
    png = _png(_img(3))
    up = lambda name, data: client.post(f"/v1/publishing/manuscripts/{posted.mid}/figures", headers=h,
                                         files={"file": (name, data, "image/png")})
    assert up("fig1.png", png).status_code == 201
    assert up("bad.png", b"junk").status_code == 400
    assert up("fig1-copy.png", _png(_img(3).resize((120, 96)))).status_code == 201
    rep = client.get(f"/v1/publishing/manuscripts/{posted.mid}/integrity", headers=h).json()
    assert rep["figures"]["status"] == "flagged" and "duplicate_figure" in rep["flags"]
    assert rep["figures"]["duplicates"][0]["scope"] == "same_manuscript"


def test_overlap_against_earlier_manuscript_and_journal_wiring(client, db, world):
    h = auth(world.a1)
    mk = lambda title, content: client.post("/v1/publishing/manuscripts", headers=h, json={
        "group_id": world.g.id, "title": title, "abstract": "a", "content": content,
        "references": ["Dup. one 10.1234/x.1", "Dup. one 10.1234/x.1"]}).json()["id"]
    first = mk("Original", BASE)
    second = mk("Copy", BASE + " plus a short new ending of a few words")
    rep = client.get(f"/v1/publishing/manuscripts/{second}/integrity", headers=h).json()
    sim = rep["similarity"]
    assert sim["status"] == "flagged" and sim["matches"][0]["manuscript_id"] == first and sim["max_overlap"] > 0.9
    assert "duplicate_reference" in rep["flags"]
    # the earlier manuscript is not flagged against the later one
    assert client.get(f"/v1/publishing/manuscripts/{first}/integrity", headers=h).json()["similarity"]["matches"] == []
