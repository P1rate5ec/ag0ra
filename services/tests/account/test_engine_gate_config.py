"""Third-pass N1 and N20, configuration side: the Keycloak realm, the edge in front of the feed engine and the engine's
source link. These tests read the checked-in files only; none of it ran against a real Keycloak, Caddy, nginx or
feed engine (UNVERIFIED live: see infra/keycloak/README.md "Engine gate")."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

INFRA = Path(__file__).resolve().parents[3] / "infra"
REALM = INFRA / "keycloak" / "agora-realm.json"
ENGINE_CLIENTS = {"zulip", "mastodon"}


@pytest.fixture(scope="module")
def realm() -> dict:
    return json.loads(REALM.read_text())


def _flow(realm: dict, alias: str) -> dict:
    return next(f for f in realm["authenticationFlows"] if f["alias"] == alias)


def _cfg(realm: dict, alias: str) -> dict:
    return next(c["config"] for c in realm["authenticatorConfig"] if c["alias"] == alias)


def test_member_role_exists_and_is_never_a_default(realm):
    assert "agora-member" in {r["name"] for r in realm["roles"]["realm"]}
    assert "agora-member" not in json.dumps(realm.get("defaultRole", {}))
    assert realm["registrationAllowed"] is True  # Agora sign-up stays open (from 13; the age check is Agora's)


def test_engine_clients_are_exactly_the_clients_without_web_origins(realm):
    """The gate's client condition is "the client has no web-origins scope". Every interactive Agora front door has
    it; the two engine clients must not. A new interactive client without it is gated (fails closed)."""
    interactive = [c for c in realm["clients"] if c.get("standardFlowEnabled", True) and not c.get("bearerOnly")]
    gated = {c["clientId"] for c in interactive if "web-origins" not in (c.get("defaultClientScopes") or [])}
    assert gated == ENGINE_CLIENTS
    for c in realm["clients"]:
        if c["clientId"] in ENGINE_CLIENTS:
            assert c["directAccessGrantsEnabled"] is False  # no password grant around the browser flows
            assert "web-origins" not in (c.get("optionalClientScopes") or [])


@pytest.mark.parametrize("where", ["browser", "registration", "reset", "post-broker"])
def test_every_way_in_ends_with_the_gate(realm, where):
    gate = _flow(realm, f"agora-engine-gate {where}")
    steps = [(e.get("authenticator"), e["requirement"], e.get("authenticatorConfig")) for e in
             sorted(gate["authenticationExecutions"], key=lambda e: e["priority"])]
    assert [s[0] for s in steps] == ["conditional-client-scope", "conditional-user-role", "deny-access-authenticator"]
    assert all(s[1] == "REQUIRED" for s in steps)
    assert _cfg(realm, steps[0][2]) == {"client_scope": "web-origins", "negate": "true"}
    assert _cfg(realm, steps[1][2]) == {"condUserRole": "agora-member", "negate": "true"}
    parents = [(f["alias"], e) for f in realm["authenticationFlows"] for e in f["authenticationExecutions"]
               if e.get("flowAlias") == gate["alias"]]
    assert len(parents) == 1 and parents[0][1]["requirement"] == "CONDITIONAL"
    parent = _flow(realm, parents[0][0])
    assert parent["topLevel"] is True
    last = max(parent["authenticationExecutions"], key=lambda e: e["priority"])
    assert last.get("flowAlias") == gate["alias"]  # after the cookie, the form, the reset and the broker login


def test_realm_bindings_use_the_gated_flows(realm):
    assert realm["browserFlow"] == "agora-browser"
    assert realm["registrationFlow"] == "agora-registration"
    assert realm["resetCredentialsFlow"] == "agora-reset-credentials"
    for idp in realm["identityProviders"]:
        assert idp["postBrokerLoginFlowAlias"] == "agora-post-broker", idp["alias"]


def test_browser_sign_in_keeps_cookie_idp_and_staff_two_step(realm):
    top = _flow(realm, "agora-browser")
    required = [e for e in top["authenticationExecutions"] if e["requirement"] == "REQUIRED"]
    assert [e.get("flowAlias") for e in required] == ["agora-browser sign-in"]  # no ALTERNATIVE next to REQUIRED
    inner = {e.get("authenticator") or e.get("flowAlias"): e["requirement"]
             for e in _flow(realm, "agora-browser sign-in")["authenticationExecutions"]}
    assert inner == {"auth-cookie": "ALTERNATIVE", "identity-provider-redirector": "ALTERNATIVE",
                     "agora-browser forms": "ALTERNATIVE"}
    forms = {e.get("flowAlias") for e in _flow(realm, "agora-browser forms")["authenticationExecutions"]}
    assert {"agora-staff-mfa-admin", "agora-staff-mfa-moderator", "agora-member-otp"} <= forms


def test_every_referenced_flow_and_config_exists(realm):
    aliases = {f["alias"] for f in realm["authenticationFlows"]}
    configs = {c["alias"] for c in realm["authenticatorConfig"]}
    for f in realm["authenticationFlows"]:
        for e in f["authenticationExecutions"]:
            assert e.get("flowAlias") is None or e["flowAlias"] in aliases, e
            assert e.get("authenticatorConfig") is None or e["authenticatorConfig"] in configs, e


def test_caddy_hides_feed_discovery_and_the_anonymous_instance_api():
    caddy = (INFRA / "caddy" / "Caddyfile").read_text()
    social = caddy[caddy.index("social.{$DOMAIN}"):]
    social = social[:social.index("\n}\n")]
    for path in ("/.well-known/webfinger", "/.well-known/host-meta", "/.well-known/nodeinfo", "/nodeinfo/*"):
        assert path in social
    assert "respond @feed_discovery 404" in social
    # The instance API is reached only with a token the engine accepts: a header that merely exists is not enough
    # (personas walk on the test server 2026-12-09: a forged bearer or session cookie got 200 and the engine version).
    block = social[social.index("handle @feed_instance {"):]
    block = block[:block.index("\n\t}\n")]
    assert re.search(r"@feed_instance path [^\n]*/api/v1/instance[^\n]*/api/v2/instance", social)
    assert "forward_auth engine-edge:8082" in block and "uri /api/v1/accounts/verify_credentials" in block
    assert re.search(r"@denied status 3xx 4xx 5xx\s+handle_response @denied \{\s+respond 404", block)
    code = "\n".join(line for line in social.splitlines() if not line.strip().startswith("#"))
    assert "_mastodon_session" not in code and "not header Authorization" not in code
    assert block.index("forward_auth") < block.index("reverse_proxy engine-edge:8082")
    assert social.index("handle @feed_instance") < social.rindex("reverse_proxy engine-edge:8082")


def test_feed_engine_source_link_and_offer_are_wired():
    compose = (INFRA / "docker-compose.yml").read_text()
    assert "SOURCE_BASE_URL: ${PUBLIC_SCHEME}://app.${DOMAIN}/licences/feed" in compose
    assert "./engine-brand/mastodon:/srv/agora-engine-source/feed-engine:ro" in compose
    edge = (INFRA / "engine-brand" / "edge" / "feed-engine.conf").read_text()
    assert "location ^~ /agora-engine/source/" in edge and "alias /srv/agora-engine-source/;" in edge
    css = (INFRA / "engine-brand" / "static" / "feed.css").read_text()
    assert ".link-footer p:has(" not in css  # the footer paragraph with the source link is no longer hidden
    notice = (INFRA / "engine-brand" / "SOURCE-NOTICE.txt").read_text()
    mounted = re.findall(r"\./engine-brand/mastodon/([\w.\-]+):/opt/mastodon/", compose)
    assert mounted and all(f"feed-engine/{name}" in notice for name in mounted)  # every replaced file is offered
    version = re.search(r"ghcr\.io/mastodon/mastodon:(v[\d.]+)@", compose).group(1)
    assert f"/tree/{version}" in notice


def test_realm_json_has_no_duplicate_keys():
    """A duplicated key (e.g. two postBrokerLoginFlowAlias on one provider) silently drops one flow on import."""
    import json
    from pathlib import Path

    def hook(pairs):
        keys = [k for k, _ in pairs]
        assert len(keys) == len(set(keys)), sorted({k for k in keys if keys.count(k) > 1})
        return dict(pairs)

    json.loads((Path(__file__).resolve().parents[3] / "infra/keycloak/agora-realm.json").read_text(), object_pairs_hook=hook)


def test_password_reset_mail_can_go_through_an_smtp_server_without_a_password(realm):
    """Personas walk on the test server (2026-12-09): the realm's SMTP had "auth": "true" with an empty user, so every
    Keycloak mail (password reset) failed ("Password based SMTP connect failed") against the test mail catcher. Auth
    stays on by default (production SMTP needs it); SMTP_AUTH=false turns it off where the relay takes no password."""
    smtp = realm["smtpServer"]
    assert smtp["auth"] == "${SMTP_AUTH:true}"
    assert smtp["user"] == "${SMTP_USER}" and smtp["password"] == "${SMTP_PASSWORD}"
