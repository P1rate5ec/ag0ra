"""The one-time sign-up age check (audit C1). Callers own the transaction (flush only).

Rules (the founder 2026-12-06): open from 13; paid, payment, escrow, deal, contract and payout features need 18+.
- The birth date is used once to work out `age_checked` (13+) and `adult_confirmed` (18+), then dropped: never stored,
  never logged, never echoed.
- Write-once: after the check, a second call with the same outcome answers the same result; a different outcome is
  refused (409). Only staff can reset the check (`staff_reset`, audited by the router), and a reset never grants
  anything: the member enters their date again.
- `adult_confirmed` comes ONLY from the birth-date check. The old `/confirm-adult` route reports the derived status
  and never upgrades anyone.
- An under-13 refusal stores a keyed hash of the sign-in subject, and one of the verified e-mail (review safety #10:
  deleting the account and signing up again gets a new subject), with an expiry (AGORA_AGE_REFUSAL_COOLDOWN_HOURS,
  default 168), so the check cannot be retried right away with another date. No date, age, email or user id is kept;
  the row is deleted when it expires (`purge_refusals`, a worker job) or when staff reset the check.
"""
from __future__ import annotations

import hashlib
import hmac
import os
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.config import get_settings
from agora.core.ids import utcnow
from agora.core.models import User

from .models import AccountAgeRefusal

MIN_AGE, ADULT_AGE = 13, 18  # decided by the founder 2026-12-06
REFUSED_DETAIL = "We can't create an Agora account for you right now."
ALREADY_DONE_DETAIL = "The age check is already done for this account. If it is wrong, contact support."


class AgeCheckError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status, self.detail = status, detail


def cooldown() -> timedelta:
    try:
        hours = int(os.environ.get("AGORA_AGE_REFUSAL_COOLDOWN_HOURS", "168"))
    except ValueError:
        hours = 168
    return timedelta(hours=max(1, hours))


def age_on(birth: date, today: date) -> int:
    return today.year - birth.year - ((today.month, today.day) < (birth.month, birth.day))


def _subject_hash(user: User) -> str:
    """Keyed hash of the sign-in subject (Keycloak `sub`; the user id for dev sign-in). Not reversible without the
    server key, and different from every other hash Agora keeps (own domain prefix)."""
    s = get_settings()
    key = hashlib.sha256(("agora-account-age-refusal:" + (s.secrets_key or s.internal_webhook_secret)).encode()).digest()
    return hmac.new(key, (user.keycloak_sub or "user:" + user.id).encode(), hashlib.sha256).hexdigest()


def _email_hash(user: User) -> str | None:
    """Keyed hash of the verified sign-in e-mail (review safety #10), normalized (lower case, "+tag" dropped), so
    deleting the account and signing up again with the same e-mail (a new subject) meets the same cooldown. Own
    domain prefix: never equal to any other hash Agora keeps; the e-mail itself is never stored here."""
    email = (user.email or "").strip().lower()
    if "@" not in email:
        return None
    local, _, domain = email.rpartition("@")
    local = local.split("+", 1)[0]
    if not local or not domain:
        return None
    s = get_settings()
    key = hashlib.sha256(("agora-account-age-refusal-email:" + (s.secrets_key or s.internal_webhook_secret)).encode()).digest()
    return hmac.new(key, f"{local}@{domain}".encode(), hashlib.sha256).hexdigest()


def _marker_hashes(user: User) -> list[str]:
    return [h for h in (_subject_hash(user), _email_hash(user)) if h]


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _refusal(db: Session, user: User, now: datetime) -> AccountAgeRefusal | None:
    live = None
    for row in db.scalars(select(AccountAgeRefusal).where(AccountAgeRefusal.subject_hash.in_(_marker_hashes(user)))):
        if _aware(row.expires_at) <= now:
            db.delete(row)
        else:
            live = live or row
    db.flush()
    return live


def is_checked(user: User) -> bool:
    return bool(user.age_checked)


def status(user: User) -> dict[str, bool]:
    return {"age_checked": bool(user.age_checked or user.adult_confirmed), "adult_confirmed": bool(user.adult_confirmed)}


def _activate(db: Session, user: User) -> None:
    if user.status == "pending":
        user.status = "active"
    db.flush()
    events.publish(db, "user.age_checked", {"user_id": user.id, "adult": user.adult_confirmed})


def confirm_age(db: Session, user: User, birth_date: date, now: datetime | None = None) -> dict[str, bool]:
    now = now or utcnow()
    today = now.astimezone(UTC).date()
    if birth_date > today or birth_date.year < today.year - 120:
        raise AgeCheckError(400, "enter a real date of birth")
    age = age_on(birth_date, today)
    adult = age >= ADULT_AGE
    if user.age_checked:  # write-once: the same answer again is fine, a different one is not
        if age >= MIN_AGE and adult == bool(user.adult_confirmed):
            return status(user)
        raise AgeCheckError(409, ALREADY_DONE_DETAIL)
    if _refusal(db, user, now) is not None:
        raise AgeCheckError(403, REFUSED_DETAIL)  # same neutral answer as the refusal itself
    if age < MIN_AGE:
        for h in _marker_hashes(user):
            db.add(AccountAgeRefusal(subject_hash=h, expires_at=now + cooldown()))
        db.flush()
        if user.zulip_user_id or user.mastodon_account_id:  # made by an older flow: switch it off (audit N5)
            from . import remote

            remote.sync(db, user)
        raise AgeCheckError(403, REFUSED_DETAIL)
    # The first real check decides both flags; an older self-declared "adult" flag is replaced by the derived one.
    # Conditional update: of two concurrent first checks exactly one writes (write-once also under races).
    res = db.execute(update(User).where(User.id == user.id, User.age_checked.is_(False))
                     .values(age_checked=True, adult_confirmed=adult).execution_options(synchronize_session=False))
    db.refresh(user)
    if res.rowcount != 1:  # type: ignore[attr-defined]
        if adult == bool(user.adult_confirmed):
            return status(user)
        raise AgeCheckError(409, ALREADY_DONE_DETAIL)
    _activate(db, user)
    return status(user)


def confirm_adult_legacy(user: User) -> dict[str, bool]:
    """`POST /confirm-adult` (older clients): report the derived status, never upgrade on a bare claim."""
    if not (user.age_checked or user.adult_confirmed):
        raise AgeCheckError(409, "finish the age check first (POST /v1/account/confirm-age)")
    return status(user)


def staff_reset(db: Session, user: User) -> dict[str, Any]:
    """Staff correction for a genuine typo: clear both flags and any refusal marker, so the member enters their date
    once more. Grants nothing by itself. The router requires a moderator and records it in the staff audit log."""
    before = status(user)
    user.age_checked, user.adult_confirmed = False, False
    db.execute(delete(AccountAgeRefusal).where(AccountAgeRefusal.subject_hash.in_(_marker_hashes(user))))
    db.flush()
    events.publish(db, "account.age_check_reset", {"user_id": user.id})
    return {"user_id": user.id, "before": before, **status(user)}


def purge_refusals(db: Session, now: datetime | None = None) -> dict[str, int]:
    """Job: delete expired refusal markers."""
    res = db.execute(delete(AccountAgeRefusal).where(AccountAgeRefusal.expires_at <= (now or utcnow())))
    db.flush()
    return {"purged": int(res.rowcount or 0)}  # type: ignore[attr-defined]
