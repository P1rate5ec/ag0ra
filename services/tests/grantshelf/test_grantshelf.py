from datetime import timedelta

import pytest

from agora.core import events
from agora.core.ids import utcnow
from agora.modules.grantshelf import api
from agora.modules.grantshelf.models import GrantLoan
from agora.modules.profile.models import Profile
from agora.modules.vault import protocol as proto
from tests.conftest import auth

PLAIN = b"Aims: we will study X. Budget: redacted."


@pytest.fixture(autouse=True)
def _on(monkeypatch):
    monkeypatch.setenv("AGORA_FLAG_GRANTSHELF", "1")


def profile(db, user, fields=("biology",), stage="postdoc"):
    db.add(Profile(user_id=user.id, display_name=user.display_name, fields=list(fields), career_stage=stage))
    db.commit()


def register_key(client, user):
    priv, pub = proto.generate_keypair()
    assert client.put("/v1/vault/keys/me", json={"public_key": pub}, headers=auth(user)).status_code in (200, 201)
    return priv, pub


def lend(client, lender, pub, part="aims_page", **meta):
    body = {"funder": "NSERC", "scheme": "Discovery", "year": 2023, "field": "biology", "outcome": "funded", **meta}
    a = client.post("/v1/grantshelf/applications", json=body, headers=auth(lender))
    assert a.status_code == 201, a.text
    enc, k = proto.encrypt_entry(PLAIN, pub)
    enc["redaction_confirmed"] = True
    r = client.put(f"/v1/grantshelf/applications/{a.json()['id']}/docs/{part}", json=enc, headers=auth(lender))
    assert r.status_code == 200, r.text
    return a.json()["id"], k


def test_flag_off(client, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_FLAG_GRANTSHELF", "0")
    u = make_user()
    r = client.get("/v1/grantshelf/search", headers=auth(u))
    assert r.status_code == 404 and r.json() == {"detail": "feature not enabled"}


def test_full_lending_flow(client, db, make_user, monkeypatch):
    lender, borrower, other = make_user("Lender"), make_user("Borrower"), make_user("Other")
    profile(db, lender)
    profile(db, borrower)
    _lpriv, lpub = register_key(client, lender)
    bpriv, bpub = register_key(client, borrower)
    app_id, k = lend(client, lender, lpub)
    assert "ciphertext" not in str(client.get("/v1/grantshelf/search?funder=nserc", headers=auth(borrower)).json())
    hits = client.get("/v1/grantshelf/search?funder=nserc&field=bio", headers=auth(borrower)).json()
    assert hits[0]["offers"] == ["aims_page"] and hits[0]["id"] == app_id and "user_id" not in str(hits[0]["lender"])
    assert client.get("/v1/grantshelf/search?funder=other", headers=auth(borrower)).json() == []

    r = client.post(f"/v1/grantshelf/applications/{app_id}/loans", json={"part": "aims_page", "message": "please"}, headers=auth(borrower))
    assert r.status_code == 201, r.text
    lid = r.json()["id"]
    assert client.post(f"/v1/grantshelf/applications/{app_id}/loans", json={"part": "aims_page"}, headers=auth(borrower)).status_code == 409
    inc = client.get("/v1/grantshelf/loans/incoming", headers=auth(lender)).json()[0]
    assert inc["borrower"]["fields"] == ["biology"]
    assert client.get("/v1/grantshelf/loans/incoming", headers=auth(other)).json() == []
    assert client.post(f"/v1/grantshelf/loans/{lid}/approve", json={"wrapped_key": proto.wrap_key(k, bpub)}, headers=auth(borrower)).status_code == 404
    assert client.get(f"/v1/grantshelf/loans/{lid}/content", headers=auth(borrower)).status_code == 410  # not approved
    got = client.get(f"/v1/grantshelf/loans/{lid}/borrower-key", headers=auth(lender)).json()["public_key"]
    assert got == bpub
    d = client.post(f"/v1/grantshelf/loans/{lid}/approve", json={"wrapped_key": proto.wrap_key(k, got), "expires_in_hours": 24}, headers=auth(lender))
    assert d.status_code == 200 and d.json()["state"] == "active"
    # terms first
    assert client.get(f"/v1/grantshelf/loans/{lid}/content", headers=auth(borrower)).status_code == 403
    assert client.post(f"/v1/grantshelf/loans/{lid}/accept-terms", headers=auth(borrower)).json()["terms_accepted"] is True
    c = client.get(f"/v1/grantshelf/loans/{lid}/content", headers=auth(borrower)).json()
    key = proto.unwrap_key(c["wrapped_key"], bpriv)
    assert proto.decrypt_entry(c["ciphertext"], c["nonce"], key) == PLAIN
    assert c["watermark_id"] and c["view_only"]
    assert client.get(f"/v1/grantshelf/loans/{lid}/content", headers=auth(other)).status_code == 404
    log = client.get(f"/v1/grantshelf/loans/{lid}/access-log", headers=auth(lender)).json()
    assert [x["action"] for x in log] == ["denied_requested", "denied_terms", "view"]
    assert client.get(f"/v1/grantshelf/loans/{lid}/access-log", headers=auth(borrower)).status_code == 404

    # thanks (assists module may or may not accept; must not crash)
    assert client.post(f"/v1/grantshelf/loans/{lid}/thanks", json={}, headers=auth(borrower)).status_code in (200, 400, 403, 409, 422)

    # revoke
    assert client.post(f"/v1/grantshelf/loans/{lid}/revoke", headers=auth(lender)).json()["state"] == "revoked"
    assert client.get(f"/v1/grantshelf/loans/{lid}/content", headers=auth(borrower)).status_code == 410

    # expiry
    loan = db.get(GrantLoan, lid)
    db.refresh(loan)
    loan.status, loan.revoked_at, loan.expires_at = "approved", None, utcnow() - timedelta(hours=1)
    db.commit()
    assert client.get(f"/v1/grantshelf/loans/{lid}/content", headers=auth(borrower)).status_code == 410


def test_upload_requires_redaction_ack_and_ownership(client, db, make_user):
    lender, other = make_user(), make_user()
    _, pub = register_key(client, lender)
    app_id, _k = lend(client, lender, pub)
    enc, _ = proto.encrypt_entry(PLAIN, pub)
    r = client.put(f"/v1/grantshelf/applications/{app_id}/docs/full_text", json=enc, headers=auth(lender))
    assert r.status_code == 422 and "redaction" in r.text
    enc["redaction_confirmed"] = True
    assert client.put(f"/v1/grantshelf/applications/{app_id}/docs/full_text", json=enc, headers=auth(other)).status_code == 404
    assert client.get(f"/v1/grantshelf/applications/{app_id}/docs/aims_page", headers=auth(other)).status_code == 404
    assert "checklist" in client.get("/v1/grantshelf/redaction-checklist", headers=auth(lender)).json()


def test_audience_limits_and_blocks(client, db, make_user, monkeypatch):
    lender, same_field, other_field, stage_ok = make_user(), make_user(), make_user(), make_user()
    for u, f, st in ((lender, "biology", "pi"), (same_field, "biology", "phd"), (other_field, "physics", "phd"), (stage_ok, "physics", "early")):
        profile(db, u, (f,), st)
    _, pub = register_key(client, lender)
    f_id, _ = lend(client, lender, pub, audience={"scope": "field", "fields": ["biology"]})
    s_id, _ = lend(client, lender, pub, funder="ERC", audience={"scope": "career_stage", "career_stages": ["early"]})
    c_id, _ = lend(client, lender, pub, funder="CIHR", audience={"scope": "connections"})
    seen = lambda u: {h["id"] for h in client.get("/v1/grantshelf/search", headers=auth(u)).json()}
    assert seen(same_field) == {f_id}
    assert seen(other_field) == set()
    assert seen(stage_ok) == {s_id}
    assert client.post(f"/v1/grantshelf/applications/{f_id}/loans", json={"part": "aims_page"}, headers=auth(other_field)).status_code == 404
    from agora.modules.requests import api as rq
    monkeypatch.setattr(rq, "are_connected", lambda d, a, b: True)
    assert c_id in seen(other_field)
    from agora.modules.moderation import api as mod
    monkeypatch.setattr(mod, "is_blocked", lambda d, a, b: True)
    assert seen(other_field) == set()


def test_withdraw_export_delete(client, db, make_user):
    lender, borrower = make_user(), make_user()
    profile(db, borrower)
    _, pub = register_key(client, lender)
    app_id, _ = lend(client, lender, pub)
    assert len(api.export_user_data(db, lender.id)["documents"]) == 1
    client.delete(f"/v1/grantshelf/applications/{app_id}", headers=auth(lender))
    assert client.get("/v1/grantshelf/search", headers=auth(borrower)).json() == []
    assert api.export_user_data(db, lender.id)["documents"] == []
    lend(client, lender, pub)
    events.publish(db, "user.deleted", {"user_id": lender.id})
    db.flush()
    assert api.export_user_data(db, lender.id)["documents"] == []
