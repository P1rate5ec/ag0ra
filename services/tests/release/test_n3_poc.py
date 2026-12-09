"""Third-pass N3 PoC (poc/C/test_poc_c3.py) turned into a post-fix regression: with the launch manifest the secure
messaging contact path is not reachable at all (it answered 200 with default settings before the fix). The
discussion-group half of that PoC is the N2 teen-safety finding (feed/groups lanes)."""
from tests.conftest import auth

KEY = "-----BEGIN PGP PUBLIC KEY BLOCK-----\nabc\n-----END PGP PUBLIC KEY BLOCK-----"
NOT_FOUND = (404, {"detail": "Not Found"})


def _r(resp):
    return resp.status_code, resp.json()


def test_stranger_cannot_reach_a_teen_through_securemsg_at_launch(launch, client, make_user):
    teen = make_user("Teen", age_checked=True, adult_confirmed=False)
    adult = make_user("Stranger")
    assert _r(client.post("/v1/securemsg/devices", json={"suite": "openpgp", "openpgp_key": KEY},
                          headers=auth(teen))) == NOT_FOUND
    assert _r(client.post("/v1/securemsg/bundles/query", json={"user_ids": [teen.id]},
                          headers=auth(adult))) == NOT_FOUND
    assert _r(client.post("/v1/securemsg/messages", json={"mode": "openpgp", "header": {}, "ciphertext": "x",
                                                          "deliveries": []}, headers=auth(adult))) == NOT_FOUND


def test_unchecked_account_cannot_use_securemsg_at_launch(launch, client, make_user):
    a = make_user(age_checked=False, adult_confirmed=False)
    assert _r(client.get("/v1/securemsg/config", headers=auth(a))) == NOT_FOUND


def test_before_the_fix_behaviour_is_what_all_mode_still_gives(client, make_user):
    """Control: with every module on (the old default) the route answers, so the 404 above is the gate's doing."""
    a = make_user("Member", age_checked=True)
    assert client.get("/v1/securemsg/config", headers=auth(a)).status_code == 200
