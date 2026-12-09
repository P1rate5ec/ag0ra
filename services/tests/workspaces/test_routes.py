from agora.core.groups import add_member
from agora.core.models import User
from agora.modules.workspaces import api, service
from tests.conftest import auth

from .conftest import create_body


def _create(client, team, **kw):
    g = team["group"].id
    return client.post(f"/v1/workspaces/groups/{g}", json=create_body(team["admin"].id, **kw), headers=auth(team["admin"]))


def test_catalog_says_web_only(client, team):
    r = client.get("/v1/workspaces/catalog", headers=auth(team["member"]))
    assert r.status_code == 200
    body = r.json()
    assert body["purchase"]["channel"] == "web" and body["purchase"]["in_app_purchase"] is False
    assert all(isinstance(p["monthly_price_minor"], int) for p in body["plans"])
    assert "can't read it" in body["privacy"]


def test_create_and_read(client, team, pay, vps, db):
    pay.fund(team["group"].id, 5000)
    r = _create(client, team)
    assert r.status_code == 201, r.text
    ws = r.json()
    assert ws["state"] == "provisioning" and ws["admin_keys"][0]["fingerprint"]
    assert "public_key" not in str(ws["admin_keys"]) and ws["purchase"]["channel"] == "web"
    g = team["group"].id
    assert client.get(f"/v1/workspaces/groups/{g}", headers=auth(team["member"])).json()["workspace"]["id"] == ws["id"]
    assert client.get(f"/v1/workspaces/{ws['id']}", headers=auth(team["outsider"])).status_code == 403
    assert client.get(f"/v1/workspaces/groups/{g}", headers=auth(team["outsider"])).status_code == 403
    ev = client.get(f"/v1/workspaces/{ws['id']}/events", headers=auth(team["member"])).json()["events"]
    assert [e["action"] for e in ev][:2] == ["requested", "charged"]
    assert api.workspace_for_group(db, g)["id"] == ws["id"]
    assert _create(client, team).status_code == 409  # one live workspace per group


def test_create_rules(client, team, pay, vps, db, make_user):
    g = team["group"].id
    assert client.post(f"/v1/workspaces/groups/{g}", json=create_body(team["member"].id),
                       headers=auth(team["member"])).status_code == 403  # not an admin
    r = client.post(f"/v1/workspaces/groups/{g}", json=create_body(team["admin"].id),
                    headers={**auth(team["admin"]), "X-Agora-Client": "ios"})
    assert r.status_code == 403  # bought on the web only
    assert _create(client, team, admin_keys=[{"user_id": team["member"].id, "public_key": "AAAA"}]).status_code == 400
    bot = User(display_name="Bot", is_agent=True, owner_user_id=team["admin"].id, adult_confirmed=True)
    db.add(bot)
    db.commit()
    add_member(db, g, bot.id, role="admin")
    db.commit()
    assert client.post(f"/v1/workspaces/groups/{g}", json=create_body(bot.id), headers=auth(bot)).status_code == 403


def test_rules_admin_fallback_and_config(client, team, pay, vps):
    ws = _create(client, team).json()
    url = f"/v1/workspaces/{ws['id']}/upload-rules"
    assert client.put(url, json={"rules": ["malware_scan"]}, headers=auth(team["member"])).status_code == 403
    r = client.put(url, json={"rules": ["malware_scan", "redact_personal_data"]}, headers=auth(team["admin"]))
    assert r.json() == {"status": "applied", "rules": ["malware_scan", "redact_personal_data"]}
    assert client.put(url, json={"rules": ["spy"]}, headers=auth(team["admin"])).status_code == 400
    cfg = client.get(url + "/config", headers=auth(team["member"])).json()
    assert '"malware_scan"' in cfg["content"] and "does not scan" in cfg["note"]


class FakeGov:
    def __init__(self):
        self.handlers, self.proposals = {}, []

    def register_action(self, action, handler):
        self.handlers[action] = handler

    def propose(self, db, group_id, proposer_id, action, payload, title):
        p = {"id": f"p{len(self.proposals)}", "group_id": group_id, "action": action, "payload": payload}
        self.proposals.append(p)
        return p

    def pass_last(self, db):
        p = self.proposals[-1]
        return self.handlers[p["action"]](db, p)


def test_rules_and_end_by_vote(client, team, pay, vps, db, monkeypatch):
    gov = FakeGov()
    service.register_governance_actions(gov)
    monkeypatch.setattr(service, "_governance", lambda: gov)
    pay.fund(team["group"].id, 5000)
    ws = _create(client, team).json()
    r = client.put(f"/v1/workspaces/{ws['id']}/upload-rules", json={"rules": ["strip_metadata", "malware_scan"]},
                   headers=auth(team["member"]))
    assert r.json()["status"] == "proposed"
    assert gov.pass_last(db)["rules"] == ["malware_scan", "strip_metadata"]
    db.commit()

    r = client.post(f"/v1/workspaces/{ws['id']}/end", headers=auth(team["admin"]))
    assert r.json()["status"] == "proposed"
    assert client.post(f"/v1/workspaces/{ws['id']}/end/confirm", json={"confirm": "Lab Group"},
                       headers=auth(team["admin"])).status_code == 403
    gov.pass_last(db)
    db.commit()
    assert client.get(f"/v1/workspaces/{ws['id']}", headers=auth(team["member"])).json()["state"] == "ended"
    assert not vps.instances


def test_end_with_admin_confirmation(client, team, pay, vps):
    pay.fund(team["group"].id, 5000)
    ws = _create(client, team).json()
    base = f"/v1/workspaces/{ws['id']}/end"
    assert client.post(base, headers=auth(team["member"])).status_code == 403
    assert client.post(base, headers=auth(team["admin"])).json()["status"] == "awaiting_confirmation"
    assert client.post(base + "/confirm", json={"confirm": "nope"}, headers=auth(team["admin"])).status_code == 400
    r = client.post(base + "/confirm", json={"confirm": "Lab Group"}, headers=auth(team["admin"]))
    assert r.json()["state"] == "ended"


def test_export_shamir_shares_and_user_export(client, team, pay, vps, db):
    ws = _create(client, team).json()
    w = f"/v1/workspaces/{ws['id']}"
    assert client.post(w + "/export", headers=auth(team["outsider"])).status_code == 403
    assert client.post(w + "/export", headers=auth(team["member"])).status_code == 202
    assert client.put(w + "/shamir", json={"k": 2, "n": 2}, headers=auth(team["admin"])).status_code == 200
    assert client.put(w + "/shamir", json={"k": 3, "n": 5}, headers=auth(team["admin"])).status_code == 400
    s = client.get(w + "/shares", headers=auth(team["member"])).json()
    assert sum(s["shares"].values()) == s["monthly_price_minor"]
    data = api.export_user_data(db, team["member"].id)
    assert data["export_requests"] and data["actions"][0]["action"] == "export_requested"
    assert api.export_user_data(db, team["admin"].id)["public_keys"][0]["fingerprint"]


def test_staff_routes_need_admin(client, team, pay, vps):
    assert client.get("/v1/workspaces/admin/operator-tasks", headers=auth(team["admin"])).status_code == 403
    assert client.post("/v1/workspaces/admin/tick", headers=auth(team["admin"], "admin")).status_code == 200


def test_retry_after_failure(client, team, pay, vps):
    vps.fail_create = True
    pay.fund(team["group"].id, 1200)
    ws = _create(client, team).json()
    # H3: the server is rented after the create commits (side-effect outbox), so the POST answers "provisioning"
    # and the failure shows on the next read.
    assert ws["state"] == "provisioning"
    ws = client.get(f"/v1/workspaces/{ws['id']}", headers=auth(team["admin"])).json()
    assert ws["state"] == "failed"
    vps.fail_create = False
    assert client.post(f"/v1/workspaces/{ws['id']}/retry", headers=auth(team["member"])).status_code == 403
    r = client.post(f"/v1/workspaces/{ws['id']}/retry", headers=auth(team["admin"]))
    assert r.json()["state"] == "provisioning" and len(pay.charges) == 1
    assert client.get(f"/v1/workspaces/{ws['id']}", headers=auth(team["admin"])).json()["state"] == "provisioning"
    assert len([c for c in vps.calls if c[0] == "create"]) == 2 and len(vps.instances) == 1


def test_app_mounts_module(client):
    assert client.get("/healthz").json() == {"status": "ok"}
    assert "workspaces" in client.app.state.modules


def test_registers_with_real_governance_if_present():
    try:
        from agora.modules.governance import service as gov_service
    except Exception:  # noqa: BLE001
        return
    assert {"workspaces.end", "workspaces.set_upload_rules"} <= set(gov_service.registered_actions())
