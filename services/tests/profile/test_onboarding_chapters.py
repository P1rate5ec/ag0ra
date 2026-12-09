"""Short onboarding (Kimi V1 plan phase 2 item 9, ui-redesign C5): chapters save independently on the server, resume
after a reload or a new sign-in, finish / finish-later, and a visibility preview that matches the real view."""
from agora.core import groups as core_groups
from agora.modules.profile import api as profile_api
from agora.modules.requests import api as requests_api
from tests.conftest import auth


def _state(client, h):
    r = client.get("/v1/profile/onboarding", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def test_new_member_needs_onboarding_and_starts_at_first_chapter(client, make_user):
    h = auth(make_user("Ada"))
    st = _state(client, h)
    assert st["needs_onboarding"] is True and st["completed"] is False and st["finished"] is False
    assert [c["chapter"] for c in st["chapters"]] == ["you", "intent", "connect"]
    assert st["resume_chapter"] == "you" and not any(c["saved"] for c in st["chapters"])
    # The older step keys stay for the mobile app and older clients.
    assert st["next_step"] == "basics" and "steps" in st


def test_chapter_one_persists_chapter_two_stays_empty(client, make_user):
    """C5: save chapter 1, 'reload' (a fresh GET, as after a page reload or signing in again), chapter 1 data is
    there, chapter 2 is empty, and the flow resumes at chapter 2."""
    u = make_user("Ada")
    h = auth(u)
    r = client.put("/v1/profile/onboarding/chapter/you", headers=h, json={"data": {
        "display_name": "Ada L", "bio": "Plankton", "fields": ["Ecology"], "methods": ["Python"], "career_stage": "postdoc"}})
    assert r.status_code == 200, r.text
    st = _state(client, auth(u))  # a new request with a new token: nothing is kept in the client
    assert st["resume_chapter"] == "intent" and st["current_chapter"] == "you" and st["minimum_met"] is True
    you, intent, _ = st["chapters"]
    assert you["saved"] and not you["skipped"] and not intent["saved"]
    me = client.get("/v1/profile/me", headers=h).json()
    assert me["fields"] == ["Ecology"] and me["bio"] == "Plankton" and me["display_name"] == "Ada L"
    assert me["goals"] == [] and me["open_questions"] == [] and not me["availability"]
    assert me["onboarding"]["resume_chapter"] == "intent"


def test_chapter_rejects_other_chapters_fields_and_unknown_chapter(client, make_user):
    h = auth(make_user())
    bad = client.put("/v1/profile/onboarding/chapter/intent", headers=h, json={"data": {"bio": "x"}})
    assert bad.status_code == 400 and "bio" in bad.text
    assert client.put("/v1/profile/onboarding/chapter/nope", headers=h, json={"data": {}}).status_code == 400
    assert _state(client, h)["chapters"][1]["saved"] is False  # nothing recorded on a refused save


def test_skip_records_chapter_without_changing_data(client, make_user):
    h = auth(make_user())
    client.patch("/v1/profile/me", headers=h, json={"goals": ["mentor"]})
    r = client.put("/v1/profile/onboarding/chapter/intent", headers=h, json={"data": {"goals": []}, "skip": True})
    assert r.status_code == 200
    intent = r.json()["chapters"][1]
    assert intent["saved"] and intent["skipped"]
    assert client.get("/v1/profile/me", headers=h).json()["goals"] == ["mentor"]  # skip never overwrites


def test_finish_later_then_finish(client, make_user):
    h = auth(make_user())
    client.put("/v1/profile/onboarding/chapter/you", headers=h, json={"data": {"fields": ["Physics"]}})
    later = client.post("/v1/profile/onboarding/later", headers=h).json()
    assert later["deferred"] is True and later["needs_onboarding"] is False and later["completed"] is False
    assert later["resume_chapter"] == "intent"  # the reminder can send them back to where they stopped
    done = client.post("/v1/profile/onboarding/finish", headers=h).json()
    assert done["finished"] is True and done["completed"] is True and done["needs_onboarding"] is False
    assert done["deferred"] is False and done["resume_chapter"] is None
    assert _state(client, h)["completed"] is True  # survives a reload


def test_agents_cannot_write_onboarding(client, make_user):
    bot = make_user(is_agent=True)
    h = auth(bot)
    assert client.put("/v1/profile/onboarding/chapter/you", headers=h, json={"data": {}}).status_code == 403
    assert client.post("/v1/profile/onboarding/finish", headers=h).status_code == 403
    assert client.post("/v1/profile/onboarding/later", headers=h).status_code == 403


def test_legacy_step_flow_still_completes(client, make_user):
    h = auth(make_user())
    for step in ("basics", "research", "goals", "open"):
        r = client.put("/v1/profile/onboarding", headers=h, json={"step": step, "skip": True})
        assert r.status_code == 200
    assert r.json()["completed"] is True and r.json()["needs_onboarding"] is False


def _audiences(resp) -> dict:
    return {a["audience"]: a["profile"] for a in resp.json()["audiences"]}


def test_preview_matches_visible_profile_for_real_viewers(client, make_user, db, social):
    """The preview uses the same filter as profile.api.visible_profile: for a real stranger, group member, follower
    and connection, the preview equals what that person is actually served."""
    owner, stranger, grp, follower, conn = (make_user(n) for n in ("Owner", "Stranger", "Grp", "Follower", "Conn"))
    h = auth(owner)
    client.patch("/v1/profile/me", headers=h, json={
        "display_name": "Owner", "bio": "my bio", "fields": ["Ecology"], "topics": ["Blooms"], "open_questions": ["why?"],
        "availability": "Tue", "visibility": {"bio": "public", "fields": "public", "topics": "followers"}})
    core_groups.create_group(db, "Shared", owner.id, [grp.id])
    social.follow(follower.mastodon_account_id, owner.mastodon_account_id)
    rid = requests_api.create_request(db, conn.id, owner.id, "hi")
    requests_api.accept_request(db, rid, owner.id)
    db.commit()

    prev = _audiences(client.post("/v1/profile/onboarding/preview", headers=h, json={}))
    db.expire_all()
    assert prev["member"] == profile_api.visible_profile(db, owner.id, stranger.id)
    assert prev["group_member"] == profile_api.visible_profile(db, owner.id, grp.id)
    assert prev["follower"] == profile_api.visible_profile(db, owner.id, follower.id)
    assert prev["connection"] == profile_api.visible_profile(db, owner.id, conn.id)
    assert prev["signed_out"] == profile_api.visible_profile(db, owner.id, None)
    # And the levels behave as the member was told.
    assert prev["member"]["bio"] == "my bio" and "topics" not in prev["member"] and "open_questions" not in prev["member"]
    assert prev["follower"]["topics"] == ["Blooms"] and "open_questions" not in prev["follower"]
    assert prev["connection"]["open_questions"] == ["why?"] and prev["connection"]["availability"] == "Tue"


def test_preview_applies_unsaved_choices_without_saving(client, make_user):
    u = make_user()
    h = auth(u)
    client.patch("/v1/profile/me", headers=h, json={"bio": "b", "visibility": {"bio": "public"}})
    prev = _audiences(client.post("/v1/profile/onboarding/preview", headers=h, json={"visibility": {"bio": "private"}}))
    assert all("bio" not in (p or {}) for p in prev.values())
    assert client.get("/v1/profile/me", headers=h).json()["visibility"]["bio"] == "public"  # nothing saved
    assert client.post("/v1/profile/onboarding/preview", headers=h, json={"visibility": {"nope": "public"}}).status_code == 400
    assert client.post("/v1/profile/onboarding/preview", headers=h, json={"visibility": {"bio": "everyone"}}).status_code == 422
