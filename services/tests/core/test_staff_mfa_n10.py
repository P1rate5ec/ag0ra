"""Third-pass audit N10 (High): staff powers from a login without a second factor (Google, Apple, ORCID, or a plain
password session in the member web app). Staff roles now count only with a recent two-step sign-in (amr/acr)."""
import time

import pytest
from fastapi import HTTPException

from agora.core import auth as A


def _claims(sub, roles, **extra):
    return {"sub": sub, "realm_access": {"roles": roles}, "azp": "agora-web", **extra}


@pytest.fixture
def token_claims(monkeypatch):
    box = {}
    monkeypatch.setattr(A, "decode_token", lambda token: box["claims"])
    return box


def _p(db, box, claims):
    box["claims"] = claims
    return A._principal("Bearer real.token.here", db, allow_banned=False, request=None)


def test_brokered_login_without_second_factor_gets_member_powers_only(db, make_user, token_claims):
    u = make_user(keycloak_sub="kc-mod")
    p = _p(db, token_claims, _claims("kc-mod", ["moderator", "admin"], amr=["google"], auth_time=int(time.time())))
    assert p.user_id == u.id and not p.is_moderator and not p.is_admin  # before the fix: both
    with pytest.raises(HTTPException) as e:
        A.require_moderator(p)
    assert e.value.status_code == 403


def test_db_admin_flag_also_needs_two_step(db, make_user, token_claims):
    make_user(keycloak_sub="kc-adm", is_admin=True)
    assert not _p(db, token_claims, _claims("kc-adm", [], amr=["pwd"], auth_time=int(time.time()))).is_admin
    assert _p(db, token_claims, _claims("kc-adm", [], amr=["pwd", "otp"], auth_time=int(time.time()))).is_admin


@pytest.mark.parametrize("extra", [{"amr": ["pwd", "otp"]}, {"amr": ["hwk"]}, {"acr": "mfa"}])
def test_two_step_token_keeps_staff_roles_from_any_client(db, make_user, token_claims, extra):
    make_user(keycloak_sub="kc-s")
    p = _p(db, token_claims, _claims("kc-s", ["moderator"], auth_time=int(time.time()), **extra))
    assert p.is_moderator


def test_stale_two_step_sign_in_does_not_count(db, make_user, token_claims):
    make_user(keycloak_sub="kc-old")
    p = _p(db, token_claims, _claims("kc-old", ["admin"], amr=["otp"], auth_time=int(time.time()) - 13 * 3600))
    assert not p.is_admin
    p = _p(db, token_claims, _claims("kc-old", ["admin"], amr=["otp"]))  # no auth_time at all
    assert not p.is_admin


def test_realm_sends_every_identity_provider_through_staff_mfa():
    import json
    from pathlib import Path

    realm = json.loads((Path(__file__).resolve().parents[3] / "infra/keycloak/agora-realm.json").read_text())
    flows = {f["alias"]: f for f in realm["authenticationFlows"]}
    assert realm["identityProviders"]
    for idp in realm["identityProviders"]:
        assert idp.get("postBrokerLoginFlowAlias") == "agora-post-broker", idp["alias"]
    post = flows["agora-post-broker"]  # shared with the engine gate (N1): a provider has one post-broker flow
    subs = [flows[e["flowAlias"]] for e in post["authenticationExecutions"] if "mfa" in e["flowAlias"]]
    assert len(subs) == 2
    for sub in subs:
        assert sub["authenticationExecutions"][0]["authenticator"] == "conditional-user-role"
        factor = flows[sub["authenticationExecutions"][1]["flowAlias"]]
        assert {e["authenticator"] for e in factor["authenticationExecutions"]} == {"webauthn-authenticator", "auth-otp-form"}
    for c in realm["clients"]:
        if c["clientId"] in ("agora-web", "agora-mobile", "agora-admin"):
            assert any(m["protocolMapper"] == "oidc-amr-mapper" for m in c["protocolMappers"]), c["clientId"]
