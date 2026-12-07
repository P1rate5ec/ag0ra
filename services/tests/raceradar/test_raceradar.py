from datetime import timedelta

from agora.core import groups as cg
from agora.core.ids import utcnow
from agora.modules.raceradar import api
from agora.modules.raceradar import client as rc
from agora.modules.raceradar.models import RadarFingerprint
from tests.conftest import auth

DRAFT = ("Sparse mixture of experts routing improves protein structure prediction with equivariant transformers "
         "trained on cryo electron microscopy density maps and evolutionary covariance features")


def _group(db, make_user, name="Lab"):
    admin = make_user(f"{name}-admin")
    member = make_user(f"{name}-member")
    g = cg.create_group(db, name, admin.id, [member.id])
    db.commit()
    return admin, member, g.id


def _register(client, user, gid, text=DRAFT, blind=False, cats=("cs.LG",)):
    fp = rc.fingerprint(text)
    return client.post(f"/v1/raceradar/groups/{gid}/fingerprints", json={
        **fp, "categories": list(cats), "label": "draft A", "blind": blind}, headers=auth(user))


def test_register_validation_and_no_text_stored(client, db, make_user):
    admin, member, gid = _group(db, make_user)
    r = _register(client, admin, gid)
    assert r.status_code == 200, r.text
    assert "vector" not in r.json() and "keyword_hashes" not in r.json()
    assert _register(client, member, gid).status_code == 403  # admins only
    outsider = make_user("x")
    assert client.get(f"/v1/raceradar/groups/{gid}/fingerprints", headers=auth(outsider)).status_code == 403
    small = rc.fingerprint("tiny draft words")
    r = client.post(f"/v1/raceradar/groups/{gid}/fingerprints", json={**small, "categories": []}, headers=auth(admin))
    assert r.status_code == 400  # minimum fingerprint size
    for col in db.query(RadarFingerprint).all():
        assert "protein" not in str(col.keyword_hashes) and col.label == "draft A"


def test_rate_limit(client, db, make_user):
    admin, _, gid = _group(db, make_user)
    codes = [_register(client, admin, gid, DRAFT + f" variant{i}").status_code for i in range(6)]
    assert codes[:5] == [200] * 5 and codes[5] == 429


def test_preprint_watch_alerts_only_owner(client, db, make_user, monkeypatch):
    admin_a, member_a, ga = _group(db, make_user, "A")
    admin_b, _, gb = _group(db, make_user, "B")
    _register(client, admin_a, ga)
    _register(client, admin_b, gb, "Bayesian hierarchical models of bird migration phenology and climate records "
              "across northern european ringing stations decades")
    from agora.modules.integrations import api as integrations

    seen = []

    def fake_new(query, since=None):
        seen.append(query)
        return [{"title": "Equivariant transformers for protein structure", "abstract": DRAFT, "arxiv_id": "2612.00001",
                 "url": "https://arxiv.org/abs/2612.00001", "authors": ["X"]},
                {"title": "Unrelated", "abstract": "galaxy rotation curves dark matter halos", "arxiv_id": "2612.00002"}]

    monkeypatch.setattr(integrations, "new_arxiv_papers", fake_new)
    out = api.run_preprint_watch(db)
    db.commit()  # visible to the app's own session (Postgres)
    assert out["alerts"] == 1 and seen == ["cs.LG"]
    a = client.get(f"/v1/raceradar/groups/{ga}/alerts", headers=auth(member_a)).json()
    assert a["alerts"][0]["paper"]["arxiv_id"] == "2612.00001" and "score" not in str(a) and a["disclaimer"]
    assert client.get(f"/v1/raceradar/groups/{gb}/alerts", headers=auth(admin_b)).json()["alerts"] == []
    assert client.get(f"/v1/raceradar/groups/{ga}/alerts", headers=auth(admin_b)).status_code == 403
    assert api.run_preprint_watch(db)["alerts"] == 0  # no duplicate alert


def test_double_blind_overlap_reveal_and_seal(client, db, make_user):
    admin_a, member_a, ga = _group(db, make_user, "A")
    admin_b, _, gb = _group(db, make_user, "B")
    admin_c, _, gc = _group(db, make_user, "C")
    _register(client, admin_a, ga, blind=True)
    _register(client, admin_b, gb, DRAFT + " ablation", blind=True)
    _register(client, admin_c, gc, DRAFT, blind=False)  # not opted in: never compared
    out = api.run_overlap_check(db)
    db.commit()  # visible to the app's own session (Postgres)
    assert out["overlaps"] == 1
    ova = client.get(f"/v1/raceradar/groups/{ga}/overlaps", headers=auth(member_a)).json()
    ovb = client.get(f"/v1/raceradar/groups/{gb}/overlaps", headers=auth(admin_b)).json()
    assert len(ova) == 1 and ova[0]["id"] == ovb[0]["id"]
    assert "other_group" not in ova[0] and gb not in str(ova[0]) and "score" not in str(ova[0])
    assert client.get(f"/v1/raceradar/groups/{gc}/overlaps", headers=auth(admin_c)).json() == []
    oid = ova[0]["id"]
    assert client.post(f"/v1/raceradar/groups/{gc}/overlaps/{oid}/consent", json={"agree": True},
                       headers=auth(admin_c)).status_code == 404
    r = client.post(f"/v1/raceradar/groups/{ga}/overlaps/{oid}/consent", json={"agree": True}, headers=auth(admin_a))
    assert r.json()["status"] == "pending" and "other_group" not in r.json()
    r = client.post(f"/v1/raceradar/groups/{gb}/overlaps/{oid}/consent", json={"agree": True}, headers=auth(admin_b))
    assert r.json()["status"] == "revealed" and r.json()["other_group"]["id"] == ga
    from agora.modules.raceradar.models import RadarOverlap

    assert len(db.get(RadarOverlap, oid).seal_ids) == 2
    # Cool-down: no new blind fingerprints right after an overlap.
    assert _register(client, admin_a, ga, DRAFT + " new", blind=True).status_code == 429


def test_overlap_expires_without_both_consents(client, db, make_user):
    admin_a, _, ga = _group(db, make_user, "A")
    admin_b, _, gb = _group(db, make_user, "B")
    _register(client, admin_a, ga, blind=True)
    _register(client, admin_b, gb, blind=True)
    api.run_overlap_check(db)
    db.commit()  # visible to the app's own session (Postgres)
    assert api.run_overlap_check(db, utcnow() + timedelta(days=15))["expired"] == 1
    db.commit()  # visible to the app's own session (Postgres)
    ov = client.get(f"/v1/raceradar/groups/{ga}/overlaps", headers=auth(admin_a)).json()[0]
    assert ov["status"] == "expired"
    r = client.post(f"/v1/raceradar/groups/{ga}/overlaps/{ov['id']}/consent", json={"agree": True}, headers=auth(admin_a))
    assert r.status_code == 409
