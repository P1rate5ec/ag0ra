"""Review 736d350 #8: onboarding 'Next' on basics sent display_name "" and wiped the member's name."""
from tests.conftest import auth


def test_blank_display_name_keeps_the_existing_name(client, make_user):
    u = make_user("Ada Lovelace")
    h = auth(u)
    assert client.patch("/v1/profile/me", json={"display_name": "Ada L."}, headers=h).status_code == 200
    r = client.patch("/v1/profile/me", json={"display_name": "  ", "bio": "maths"}, headers=h)
    assert r.status_code == 200, r.text
    me = client.get("/v1/profile/me", headers=h).json()
    assert me["display_name"] == "Ada L." and me["bio"] == "maths"


def test_profile_of_member_without_profile_row_shows_account_name(client, make_user):
    """Review #10: GET /profile/{id} 404'd for members who never opened their profile (raw ids in the web)."""
    viewer, other = make_user("Viewer"), make_user("Bea Quiet")
    r = client.get(f"/v1/profile/{other.id}", headers=auth(viewer))
    assert r.status_code == 200, r.text
    assert r.json() == {"user_id": other.id, "display_name": "Bea Quiet"}


def test_private_display_name_falls_back_to_account_name(client, make_user):
    """Review #9: a private profile name left the profile heading empty."""
    viewer, other = make_user("Viewer"), make_user("Cy Account")
    h = auth(other)
    r = client.patch("/v1/profile/me", json={"display_name": "Cy Chosen", "visibility": {"display_name": "private"}}, headers=h)
    assert r.status_code == 200, r.text
    body = client.get(f"/v1/profile/{other.id}", headers=auth(viewer)).json()
    assert body["display_name"]  # never blank
