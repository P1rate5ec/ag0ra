"""Audit C1: the age check is write-once, adult status comes only from it, and an under-13 refusal cannot be retried
right away. Staff can reset a genuine typo (audited); a reset grants nothing."""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select

from agora.core.ids import utcnow
from agora.modules.account import agegate
from agora.modules.account.api import is_adult
from agora.modules.account.models import AccountAgeRefusal
from agora.modules.staffaudit.models import StaffAccess
from tests.conftest import auth

AGE = "/v1/account/confirm-age"
ADULT = "/v1/account/confirm-adult"


def _birth(years_ago: int) -> str:
    t = date.today()
    return date(t.year - years_ago, t.month, min(t.day, 28)).isoformat()


def test_teen_cannot_upgrade_with_confirm_adult(client, db, make_user):
    """The audit's proof of concept: a 14-year-old called /confirm-adult and became an adult."""
    teen = make_user("Teen", adult_confirmed=False, status="pending")
    assert client.post(AGE, json={"birth_date": _birth(14)}, headers=auth(teen)).json() == \
        {"age_checked": True, "adult_confirmed": False}
    r = client.post(ADULT, json={"confirm": True}, headers=auth(teen))
    assert r.status_code == 200 and r.json() == {"age_checked": True, "adult_confirmed": False}
    db.refresh(teen)
    assert teen.age_checked and not teen.adult_confirmed
    assert not is_adult(db, teen.id)


def test_age_check_is_write_once(client, db, make_user):
    teen = make_user("Teen", adult_confirmed=False)
    assert client.post(AGE, json={"birth_date": _birth(15)}, headers=auth(teen)).status_code == 200
    # the same outcome again is answered the same; a different (older) date is refused
    assert client.post(AGE, json={"birth_date": _birth(16)}, headers=auth(teen)).json()["adult_confirmed"] is False
    r = client.post(AGE, json={"birth_date": _birth(30)}, headers=auth(teen))
    assert r.status_code == 409
    assert client.post(AGE, json={"birth_date": _birth(9)}, headers=auth(teen)).status_code == 409
    db.refresh(teen)
    assert teen.age_checked and not teen.adult_confirmed


def test_adult_cannot_be_downgraded_by_a_second_call(client, db, make_user):
    grown = make_user("Grown", adult_confirmed=False)
    client.post(AGE, json={"birth_date": _birth(30)}, headers=auth(grown))
    assert client.post(AGE, json={"birth_date": _birth(15)}, headers=auth(grown)).status_code == 409
    db.refresh(grown)
    assert grown.adult_confirmed


def test_legacy_self_declared_flag_is_replaced_by_the_check(client, db, make_user):
    legacy = make_user("Legacy", adult_confirmed=True, age_checked=False)  # old bare /confirm-adult
    assert client.post(AGE, json={"birth_date": _birth(15)}, headers=auth(legacy)).json()["adult_confirmed"] is False
    db.refresh(legacy)
    assert legacy.age_checked and not legacy.adult_confirmed


def test_under_13_refusal_blocks_an_immediate_retry_and_stores_no_date(client, db, make_user):
    kid = make_user("Kid", adult_confirmed=False, keycloak_sub="kc-kid")
    r = client.post(AGE, json={"birth_date": _birth(10)}, headers=auth(kid))
    assert r.status_code == 403 and r.json()["detail"] == agegate.REFUSED_DETAIL
    r = client.post(AGE, json={"birth_date": _birth(30)}, headers=auth(kid))
    assert r.status_code == 403 and r.json()["detail"] == agegate.REFUSED_DETAIL  # same neutral answer
    db.refresh(kid)
    assert not kid.age_checked and not kid.adult_confirmed
    rows = db.scalars(select(AccountAgeRefusal)).all()
    assert len(rows) == 2  # keyed hashes of the subject and of the e-mail (review safety #10)
    stored = "".join(f"{r.subject_hash}{r.expires_at}" for r in rows)
    assert "kc-kid" not in stored and kid.id not in stored and kid.email not in stored
    assert all(str(date.today().year - 10) not in r.subject_hash for r in rows)


def test_refusal_expires_after_the_cooldown(db, make_user):
    kid = make_user("Kid", adult_confirmed=False, keycloak_sub="kc-kid2")
    now = utcnow()
    try:
        agegate.confirm_age(db, kid, date(now.year - 10, 1, 1), now=now)
    except agegate.AgeCheckError as exc:
        assert exc.status == 403
    later = now + agegate.cooldown() + timedelta(minutes=1)
    assert agegate.confirm_age(db, kid, date(now.year - 20, 1, 1), now=later)["adult_confirmed"] is True
    assert agegate.purge_refusals(db, later)["purged"] == 0  # the expired marker was already dropped


def test_purge_job_removes_expired_markers(db):
    db.add(AccountAgeRefusal(subject_hash="a" * 64, expires_at=utcnow() - timedelta(hours=1)))
    db.add(AccountAgeRefusal(subject_hash="b" * 64, expires_at=utcnow() + timedelta(hours=1)))
    db.flush()
    assert agegate.purge_refusals(db)["purged"] == 1
    from agora.jobs import all_jobs

    assert {"account.purge_age_refusals", "account.retry_erasures"} <= {j.name for j in all_jobs() if j.available}


def test_staff_reset_for_a_typo_is_audited_and_grants_nothing(client, db, make_user):
    mod = make_user("Mod")
    typo = make_user("Typo", adult_confirmed=False, keycloak_sub="kc-typo")
    assert client.post(AGE, json={"birth_date": _birth(5)}, headers=auth(typo)).status_code == 403  # meant 1995
    url = f"/v1/account/admin/users/{typo.id}/age-check/reset"
    assert client.post(url, json={"reason": "support ticket 12"}, headers=auth(typo)).status_code == 403
    assert client.post(url, json={"reason": "support ticket 12"}, headers=auth(mod)).status_code == 403
    r = client.post(url, json={"reason": "support ticket 12"}, headers=auth(mod, "moderator"))
    assert r.status_code == 200 and r.json()["age_checked"] is False and r.json()["adult_confirmed"] is False
    assert db.scalars(select(StaffAccess).where(StaffAccess.action == "account.age_check_reset")).first() is not None
    assert client.post(AGE, json={"birth_date": _birth(31)}, headers=auth(typo)).json()["adult_confirmed"] is True


def test_staff_cannot_reset_their_own_check(client, make_user):
    mod = make_user("Mod")
    r = client.post(f"/v1/account/admin/users/{mod.id}/age-check/reset", json={"reason": "mine"},
                    headers=auth(mod, "moderator"))
    assert r.status_code == 403


def test_staff_reset_switches_the_chat_and_feed_accounts_off_until_checked_again(client, db, make_user, chat, social):
    """Review (safety) #2: the reset used to revoke only the sign-in role, so the linked chat and feed accounts kept
    running for a member who is no longer age-checked."""
    from agora.core import sideeffects

    mod = make_user("Mod")
    u = make_user("Member", age_checked=True, adult_confirmed=True)
    u.zulip_user_id, u.mastodon_account_id = "z-77", "m-77"
    db.commit()
    r = client.post(f"/v1/account/admin/users/{u.id}/age-check/reset", json={"reason": "typo fix"},
                    headers=auth(mod, "moderator"))
    assert r.status_code == 200, r.text
    db.expire_all()
    rows = db.execute(select(sideeffects.SideEffect).where(sideeffects.SideEffect.kind == "account.remote_state")
                      ).scalars().all()
    assert {r.payload["target"] for r in rows} == {"chat", "feed"}
    sideeffects.drain(db)
    assert "z-77" in str(chat.calls) and "m-77" in str(social.calls)


def test_under_13_cooldown_survives_delete_and_sign_up_again_with_the_same_email(db, make_user):
    """Review safety #10: the refusal marker was keyed only by the sign-in subject, so a new account (new subject)
    with the same e-mail could retry at once. Now a keyed hash of the e-mail is kept too (never the e-mail)."""
    import pytest

    first = make_user("Kid", email="Kid+one@Example.org", keycloak_sub="kc-1", adult_confirmed=False, status="pending")
    with pytest.raises(agegate.AgeCheckError):
        agegate.confirm_age(db, first, date.today().replace(year=date.today().year - 10, day=1))
    markers = db.scalars(select(AccountAgeRefusal)).all()
    assert len(markers) == 2 and all("kid" not in m.subject_hash for m in markers)
    again = make_user("Kid again", email="kid@example.org", keycloak_sub="kc-2", adult_confirmed=False, status="pending")
    with pytest.raises(agegate.AgeCheckError) as e:
        agegate.confirm_age(db, again, date(date.today().year - 20, 1, 1))
    assert e.value.status == 403  # before the fix: accepted as an adult
    other = make_user("Other", email="other@example.org", keycloak_sub="kc-3", adult_confirmed=False, status="pending")
    assert agegate.confirm_age(db, other, date(date.today().year - 20, 1, 1))["adult_confirmed"] is True
    agegate.staff_reset(db, again)  # clears the e-mail marker; the first account's own subject marker stays
    assert len(db.scalars(select(AccountAgeRefusal)).all()) == 1
    assert agegate.confirm_age(db, again, date(date.today().year - 20, 1, 1))["adult_confirmed"] is True
