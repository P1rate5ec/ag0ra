from agora.core import groups as cg
from tests.conftest import auth

DESC = "western blot antibody protein quantification lab"
Q = "Has anyone tried the western blot antibody protocol from Smith 2024?"


def _world(db, make_user, n=4):
    asker = make_user("asker")
    members = []
    gids = []
    for i in range(n):
        u = make_user(f"m{i}")
        members.append(u)
        gids.append(cg.create_group(db, f"Lab {i}", u.id, description=DESC, ai_policy="read").id)
    other = make_user("astro")
    cg.create_group(db, "Astro", other.id, description="galaxy telescope spectra cosmology")
    db.commit()
    return asker, members, gids


def _inbox(client, user, gid):
    r = client.get(f"/v1/tally/groups/{gid}/inbox", headers=auth(user))
    assert r.status_code == 200, r.text
    return r.json()


def test_route_inbox_and_k_anonymous_tally(client, db, make_user):
    asker, members, gids = _world(db, make_user)
    r = client.post("/v1/tally/questions", json={"text": Q, "tags": ["western blot"]}, headers=auth(asker))
    assert r.status_code == 200, r.text
    qid = r.json()["id"]
    assert r.json()["released"] is False
    assert "group" not in str(r.json()).lower().replace("groups have", "")

    # The unrelated group gets nothing; related groups each see it, with no asker identity.
    items = _inbox(client, members[0], gids[0])
    assert len(items) == 1 and "asker" not in str(items[0])
    # Non-members cannot read another group's inbox.
    assert client.get(f"/v1/tally/groups/{gids[0]}/inbox", headers=auth(asker)).status_code == 403
    assert client.post(f"/v1/tally/inbox/{items[0]['id']}/respond", json={"choice": "count"},
                       headers=auth(members[1])).status_code == 404

    def respond(i, body):
        d = _inbox(client, members[i], gids[i])[0]
        r = client.post(f"/v1/tally/inbox/{d['id']}/respond", json=body, headers=auth(members[i]))
        assert r.status_code == 200, r.text

    respond(0, {"choice": "answer", "tried": True, "outcome": "could_not_reproduce", "note": "antibody lot mattered"})
    respond(1, {"choice": "answer", "tried": True, "outcome": "could_not_reproduce"})
    view = client.get(f"/v1/tally/questions/{qid}", headers=auth(asker)).json()
    assert view["released"] is False and "notes" not in view and "responded" not in view
    respond(2, {"choice": "count"})
    respond(3, {"choice": "silent"})
    view = client.get(f"/v1/tally/questions/{qid}", headers=auth(asker)).json()
    assert view["released"] is True
    assert view["responded"] == 3 and view["tried"] == 2
    assert view["outcomes"]["could_not_reproduce"] == 2
    assert view["notes"] == ["antibody lot mattered"]
    assert "2 tried, 2 couldn't reproduce it" == view["summary"]
    for gid in gids:
        assert gid not in str(view)
    # Only the asker sees the tally.
    assert client.get(f"/v1/tally/questions/{qid}", headers=auth(members[0])).status_code == 404


def test_one_decision_per_group_and_agents_cannot_answer(client, db, make_user):
    asker, members, gids = _world(db, make_user, n=1)
    bot = make_user("bot", is_agent=True)
    cg.add_member(db, gids[0], bot.id)
    db.commit()
    client.post("/v1/tally/questions", json={"text": Q}, headers=auth(asker))
    d = _inbox(client, members[0], gids[0])[0]
    assert client.post(f"/v1/tally/inbox/{d['id']}/respond", json={"choice": "count"}, headers=auth(bot)).status_code == 403
    assert client.post(f"/v1/tally/inbox/{d['id']}/respond", json={"choice": "count"}, headers=auth(members[0])).status_code == 200
    assert client.post(f"/v1/tally/inbox/{d['id']}/respond", json={"choice": "count"}, headers=auth(members[0])).status_code == 409


def test_opt_out_k_bounds_and_rate_limit(client, db, make_user):
    asker, members, gids = _world(db, make_user, n=1)
    r = client.put(f"/v1/tally/groups/{gids[0]}/settings", json={"opted_out": True}, headers=auth(members[0]))
    assert r.status_code == 200
    client.post("/v1/tally/questions", json={"text": Q}, headers=auth(asker))
    assert _inbox(client, members[0], gids[0]) == []
    assert client.post("/v1/tally/questions", json={"text": Q, "k": 1}, headers=auth(asker)).status_code == 400
    for _ in range(4):
        assert client.post("/v1/tally/questions", json={"text": Q}, headers=auth(asker)).status_code == 200
    assert client.post("/v1/tally/questions", json={"text": Q}, headers=auth(asker)).status_code == 429


def test_ai_draft_from_private_notes(client, db, make_user, fake_llm):
    asker, members, gids = _world(db, make_user, n=1)
    m, gid = members[0], gids[0]
    # No notes -> no draft, no LLM call.
    client.post("/v1/tally/questions", json={"text": Q}, headers=auth(asker))
    d = _inbox(client, m, gid)[0]
    assert client.post(f"/v1/tally/inbox/{d['id']}/draft", headers=auth(m)).json()["ai_draft"] is None
    assert fake_llm.calls == []
    client.post(f"/v1/tally/groups/{gid}/notes", json={"text": "We ran the western blot antibody protocol; failed twice"},
                headers=auth(m))
    fake_llm.responses.append("Your notes say you tried it and it failed twice.")
    out = client.post(f"/v1/tally/inbox/{d['id']}/draft", headers=auth(m)).json()
    assert out["ai_draft"].startswith("Your notes say") and out["ai_label"]
    call = fake_llm.calls[-1]
    assert "Smith 2024" not in call["system"] and "failed twice" not in call["system"]
    assert client.get(f"/v1/tally/groups/{gid}/notes", headers=auth(asker)).status_code == 403
