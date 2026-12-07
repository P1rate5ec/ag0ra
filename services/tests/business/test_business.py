from agora.core.events import publish
from agora.modules.business import api, plans
from agora.modules.business.models import BusinessOrg
from tests.conftest import auth

BRIEF = {"category": "beta_testing", "title": "Test our protein tool",
         "body": "We need structural biologists to try a folding pipeline for two weeks.", "fields": ["Biology"]}


def make_org(client, owner, kind="startup", name="Fold Labs"):
    r = client.post("/v1/business/orgs", json={"name": name, "kind": kind, "fields": ["Biology"],
                                               "looking_for": ["beta_testing"]}, headers=auth(owner))
    assert r.status_code == 201, r.text
    return r.json()


def test_plans_members_free_and_never_for_sale(client, make_user):
    u = make_user()
    body = client.get("/v1/business/plans", headers=auth(u)).json()
    assert body["members_pay"] == 0
    assert any("Searching" in x for x in body["never_for_sale"])
    assert {p["id"] for p in body["plans"]} == set(plans.PLANS)


def test_create_org_directory_and_page(client, make_user):
    owner, viewer = make_user("Owner"), make_user("Viewer")
    org = make_org(client, owner)
    assert org["slug"] == "fold-labs" and org["my_role"] == "owner" and org["plan_label"] == "Startup listing"
    d = client.get("/v1/business/directory?kind=startup&field=biology", headers=auth(viewer)).json()
    assert [o["slug"] for o in d] == ["fold-labs"]
    page = client.get("/v1/business/orgs/fold-labs", headers=auth(viewer)).json()
    assert page["my_role"] is None and "created_by" not in page and "seats" not in page
    assert make_org(client, owner)["slug"] == "fold-labs-2"


def test_agents_cannot_create_orgs(client, make_user):
    owner = make_user("Owner")
    bot = make_user("Bot", is_agent=True, owner_user_id=owner.id)
    r = client.post("/v1/business/orgs", json={"name": "Bot Co"}, headers=auth(bot))
    assert r.status_code == 403


def test_free_plan_brief_limit_and_hand_flow(client, db, make_user, chat):
    owner, member = make_user("Owner"), make_user("Member")
    make_org(client, owner)
    r = client.post("/v1/business/orgs/fold-labs/briefs", json=BRIEF, headers=auth(owner))
    assert r.status_code == 201, r.text
    brief_id = r.json()["id"]
    assert client.post("/v1/business/orgs/fold-labs/briefs", json=BRIEF, headers=auth(owner)).status_code == 409
    feed = client.get("/v1/business/briefs", headers=auth(member)).json()
    assert feed[0]["id"] == brief_id and feed[0]["org"]["slug"] == "fold-labs"
    r = client.post(f"/v1/business/briefs/{brief_id}/hands", json={"note": "I run AlphaFold daily"}, headers=auth(member))
    assert r.status_code == 201
    assert client.post(f"/v1/business/briefs/{brief_id}/hands", json={}, headers=auth(member)).status_code == 409
    hands = client.get("/v1/business/orgs/fold-labs/hands", headers=auth(owner)).json()
    assert hands[0]["note"] == "I run AlphaFold daily"
    assert hands[0]["member"]["pen_name"] == "Agora member"  # no pen name set: neutral label, never the real name
    assert "Member" not in str(hands) and member.id not in str(hands)
    assert client.get("/v1/business/orgs/fold-labs/hands", headers=auth(member)).status_code == 403
    r = client.post(f"/v1/business/hands/{hands[0]['id']}/answer", json={"accept": True}, headers=auth(owner))
    assert r.json()["status"] == "accepted" and r.json()["conversation_id"]
    assert chat.called("open_dm")


def test_intro_needs_paid_plan_optin_and_quota(client, db, make_user):
    owner, member, admin = make_user("Owner"), make_user("Member"), make_user("Admin")
    make_org(client, owner)
    intro = {"user_id": member.id, "category": "beta_testing", "message": "Would you try our folding pipeline?"}
    r = client.post("/v1/business/orgs/fold-labs/intros", json=intro, headers=auth(owner))
    assert r.status_code == 403 and "paid plan" in r.json()["detail"]
    assert client.post("/v1/business/orgs/fold-labs/plan-requests", json={"plan": "startup_plus"},
                       headers=auth(owner)).status_code == 201
    assert client.post("/v1/business/admin/orgs/fold-labs/plan", json={"plan": "startup_plus"},
                       headers=auth(owner)).status_code == 403
    assert client.post("/v1/business/admin/orgs/fold-labs/plan", json={"plan": "startup_plus"},
                       headers=auth(admin, "admin")).status_code == 200
    r = client.post("/v1/business/orgs/fold-labs/intros", json=intro, headers=auth(owner))
    assert r.status_code == 403 and r.json()["detail"] == "this member is not taking intro requests for that"
    client.put("/v1/business/me/optin", json={"categories": ["hiring"]}, headers=auth(member))
    r2 = client.post("/v1/business/orgs/fold-labs/intros", json=intro, headers=auth(owner))
    assert r2.json()["detail"] == r.json()["detail"]  # wrong category looks the same as no opt-in
    client.put("/v1/business/me/optin", json={"categories": ["beta_testing"]}, headers=auth(member))
    r = client.post("/v1/business/orgs/fold-labs/intros", json=intro, headers=auth(owner))
    assert r.status_code == 201, r.text
    assert client.post("/v1/business/orgs/fold-labs/intros", json=intro, headers=auth(owner)).status_code == 409
    mine = client.get("/v1/business/me", headers=auth(member)).json()
    assert mine["intros"][0]["org"] == "Fold Labs"
    r = client.post(f"/v1/business/intros/{mine['intros'][0]['id']}/answer", json={"accept": False}, headers=auth(member))
    assert r.json()["status"] == "declined"
    client.post("/v1/business/me/stop-all", headers=auth(member))
    assert not api.accepts_intros(db, member.id, "beta_testing")
    usage = client.get("/v1/business/orgs/fold-labs/usage", headers=auth(owner)).json()
    assert usage["intros_used"] == 1 and usage["intros_quota"] == 15


def test_seat_invite_needs_acceptance(client, make_user):
    owner, staff = make_user("Owner"), make_user("Staff")
    make_org(client, owner)
    r = client.post("/v1/business/orgs/fold-labs/seats", json={"user_id": staff.id}, headers=auth(owner))
    seat_id = r.json()["seat_id"]
    assert client.post("/v1/business/orgs/fold-labs/briefs", json=BRIEF, headers=auth(staff)).status_code == 403
    client.post(f"/v1/business/seats/{seat_id}/answer", json={"accept": True}, headers=auth(staff))
    assert client.post("/v1/business/orgs/fold-labs/briefs", json=BRIEF, headers=auth(staff)).status_code == 201
    r = client.post("/v1/business/orgs/fold-labs/seats", json={"user_id": make_user().id}, headers=auth(owner))
    assert r.status_code == 409  # free plan: 2 seats


def test_business_kind_cannot_take_startup_plan_and_suspension_hides(client, make_user):
    owner, mod, viewer = make_user("Owner"), make_user("Mod"), make_user("Viewer")
    org = make_org(client, owner, kind="business", name="Big Pharma")
    assert org["plan_label"] == "Business"
    r = client.post("/v1/business/orgs/big-pharma/plan-requests", json={"plan": "startup_plus"}, headers=auth(owner))
    assert r.status_code == 400
    client.post("/v1/business/admin/orgs/big-pharma/status", json={"verified": True}, headers=auth(mod, "moderator"))
    assert client.get("/v1/business/orgs/big-pharma", headers=auth(viewer)).json()["verified"] is True
    client.post("/v1/business/admin/orgs/big-pharma/status", json={"status": "suspended"}, headers=auth(mod, "moderator"))
    assert client.get("/v1/business/orgs/big-pharma", headers=auth(viewer)).status_code == 404


def test_user_deleted_erases_and_suspends_orphan_org(client, db, make_user):
    owner, member = make_user("Owner"), make_user("Member")
    make_org(client, owner)
    client.put("/v1/business/me/optin", json={"categories": ["hiring"]}, headers=auth(member))
    publish(db, "user.deleted", {"user_id": owner.id})
    publish(db, "user.deleted", {"user_id": member.id})
    db.commit()
    assert not api.accepts_intros(db, member.id, "hiring")
    assert db.query(BusinessOrg).one().status == "suspended"
    assert api.orgs_of(db, owner.id) == []
