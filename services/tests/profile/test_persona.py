from agora.modules.profile import api
from tests.conftest import auth


def test_persona_badges(client, make_user, db):
    u = make_user("Real Name", orcid="0000-0001")
    h = auth(u)
    client.patch("/v1/profile/me", headers=h, json={"career_stage": "postdoc", "fields": ["Physics"]})
    assert client.put("/v1/profile/persona", headers=h, json={"pen_name": "Real Name"}).status_code == 400
    r = client.put("/v1/profile/persona", headers=h, json={"pen_name": "Quark42", "show_badges": ["orcid", "career"]})
    assert r.status_code == 200
    db.expire_all()
    p = api.persona_for(db, u.id)
    assert p["badges"] == ["ORCID-verified"] and "user_id" not in p and "Real" not in str(p)
    mod = make_user("Mod")
    assert client.post(f"/v1/profile/persona/{u.id}/verify-career", headers=h).status_code == 403
    assert client.post(f"/v1/profile/persona/{u.id}/verify-career", headers=auth(mod, "moderator")).status_code == 200
    db.expire_all()
    assert api.persona_for(db, u.id)["badges"] == ["ORCID-verified", "Postdoc, physics"]


def test_pen_name_unique(client, make_user):
    a, b = make_user(), make_user()
    assert client.put("/v1/profile/persona", headers=auth(a), json={"pen_name": "Quark42"}).status_code == 200
    assert client.put("/v1/profile/persona", headers=auth(b), json={"pen_name": "quark42"}).status_code == 409
    assert client.get("/v1/profile/persona", headers=auth(b)).status_code == 404
