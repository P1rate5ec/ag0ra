"""Younger members: nothing public by default, and no profile at all for signed-out viewers."""
from agora.modules.profile import api, service
from agora.modules.profile.schemas import ProfileIn
from tests.conftest import auth


def test_minor_defaults_to_matches_and_hidden_from_signed_out(client, db, make_user):
    kid = make_user("Kid", age_checked=True, adult_confirmed=False)
    adult, viewer = make_user("Adult"), make_user("Viewer")
    for u in (kid, adult):
        service.apply(db, u.id, ProfileIn(display_name=u.display_name, bio="b", fields=["Physics"], languages=["en"],
                                          timezone="UTC", career_stage="student"))
    db.commit()
    row = service.get_row(db, kid.id)
    assert {service.level_of(row, f) for f in service.CONTENT_FIELDS} == {"matches"}
    assert service.level_of(service.get_row(db, adult.id), "languages") == "public"
    assert api.visible_profile(db, kid.id, None) is None
    assert api.visible_profile(db, adult.id, None)["languages"] == ["en"]
    seen = api.visible_profile(db, kid.id, viewer.id)
    assert seen is not None and "languages" not in seen and "fields" not in seen and seen["display_name"] == "Kid"
    me = client.get("/v1/profile/me", headers=auth(kid)).json()
    assert me["visibility"]["timezone"] == "matches"


def test_minor_without_profile_hidden_from_signed_out(db, make_user):
    kid = make_user("Kid", age_checked=True, adult_confirmed=False)
    assert api.visible_profile(db, kid.id, None) is None
    assert api.visible_profile(db, kid.id, make_user().id) == {"user_id": kid.id, "display_name": "Kid"}


def test_minor_explicit_choice_is_kept(db, make_user):
    kid = make_user("Kid", age_checked=True, adult_confirmed=False)
    service.apply(db, kid.id, ProfileIn(languages=["en"], visibility={"languages": "public"}))
    assert service.level_of(service.get_row(db, kid.id), "languages") == "public"
