"""E-mail: security notices (sent at once) and the daily digest, with a signed one-click unsubscribe link (CASL).

Plain text, Agora-branded. Bodies of notifications (which can be private message text) are left out unless the
member opted in with `email_include_body`; security notices carry their own text (it is about the account).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.config import get_settings
from agora.core.ids import utcnow
from agora.core.models import User

from . import claim, emailer
from .models import EmailOutbox, NotificationItem, NotificationPreference

log = logging.getLogger("agora.notifications.mail")
MAX_ATTEMPTS = 6
DIGEST_EVERY = timedelta(hours=23)  # the job runs hourly; once a day, give or take its interval
DIGEST_MAX_ITEMS = 30
SECURITY_PREFIX = "security."
_PURPOSE = b"agora.notifications.unsubscribe:"


def aware(dt: datetime | None) -> datetime | None:
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=UTC)  # SQLite returns naive datetimes


def is_security(kind: str) -> bool:
    return kind.startswith(SECURITY_PREFIX)


# ---- unsubscribe tokens ----------------------------------------------------------------------

def _key() -> bytes:
    s = get_settings()
    return (s.secrets_key or s.internal_webhook_secret).encode()


def _sig(user_id: str) -> str:
    mac = hmac.new(_key(), _PURPOSE + user_id.encode(), hashlib.sha256).digest()[:18]
    return base64.urlsafe_b64encode(mac).rstrip(b"=").decode()


def unsubscribe_token(user_id: str) -> str:
    """No expiry on purpose: CASL wants the link to keep working for at least 60 days after sending."""
    uid = base64.urlsafe_b64encode(user_id.encode()).rstrip(b"=").decode()
    return f"{uid}.{_sig(user_id)}"


def user_from_token(token: str) -> str | None:
    try:
        uid_part, sig = token.split(".", 1)
        user_id = base64.urlsafe_b64decode(uid_part + "=" * (-len(uid_part) % 4)).decode()
    except (ValueError, UnicodeDecodeError):
        return None
    return user_id if user_id and hmac.compare_digest(sig, _sig(user_id)) else None


def unsubscribe_url(user_id: str) -> str:
    return f"{get_settings().public_base_url.rstrip('/')}/v1/notifications/unsubscribe?token={unsubscribe_token(user_id)}"


def _footer(user_id: str, security: bool) -> str:
    lines = ["", "-- ", "Agora: the free market of ideas",
             "Change what Agora e-mails you in Settings > Notifications.",
             f"Unsubscribe from Agora e-mail digests with one click: {unsubscribe_url(user_id)}"]
    if security:
        lines.append("Security notices about your own account are always sent, even after you unsubscribe.")
    return "\n".join(lines) + "\n"


# ---- queue and send --------------------------------------------------------------------------

def queue(db: Session, user_id: str, kind: str, subject: str, text: str, now: datetime | None = None) -> EmailOutbox:
    row = EmailOutbox(user_id=user_id, kind=kind[:64], subject=subject[:300], text=text,
                      next_attempt_at=now or utcnow())
    db.add(row)
    db.flush()
    return row


def queue_security(db: Session, user_id: str, kind: str, title: str, body: str, now: datetime) -> EmailOutbox | None:
    user = db.get(User, user_id)
    if user is None or not user.email or user.status == "deleted" or user.is_agent:
        return None
    text = f"Hello,\n\n{title}\n" + (f"\n{body}\n" if body else "") + \
        "\nIf this was not you, open Agora, go to Settings > Security and sign out of other sessions.\n"
    row = queue(db, user_id, kind, f"Agora security notice: {title}"[:300], text + _footer(user_id, True), now)
    send_row(db, row, now)  # at once; on failure the outbox job retries
    return row


def _headers(user_id: str) -> dict[str, str]:
    return {"List-Unsubscribe": f"<{unsubscribe_url(user_id)}>", "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"}


def send_row(db: Session, row: EmailOutbox, now: datetime | None = None, durable: bool = False) -> str:
    """Claim the row (claim.py: one sender per row), send it, record the outcome. Returns the row's status, or
    "claimed" when another sender holds it (or it is not due)."""
    now = now or utcnow()
    got = claim.claim(db, EmailOutbox, row.id, now)
    if got is None:
        db.refresh(row)
        return "claimed"
    token = got.claimed_by
    user = db.get(User, row.user_id)
    if user is None or not user.email or user.status == "deleted":
        claim.finish(db, EmailOutbox, row, token, status="skipped")
        return row.status
    if row.attempts > MAX_ATTEMPTS:  # claimed again after senders kept dying mid-send
        claim.finish(db, EmailOutbox, row, token, status="failed", last_error="sender lease expired")
        return row.status
    claim.commit_point(db, durable)  # the claim is durable before the provider call (inside the worker)
    try:
        emailer.get_email_sender().send(emailer.Email(user.email, row.subject, row.text, _headers(row.user_id),
                                                      idempotency_key=row.id))
        values: dict = {"status": "sent"}
    except Exception as exc:  # noqa: BLE001 - recorded and retried
        err = type(exc).__name__[:300]
        values = {"last_error": err}
        if row.attempts >= MAX_ATTEMPTS:
            values["status"] = "failed"
        else:
            values.update(status="pending", next_attempt_at=now + timedelta(seconds=60 * 2 ** (row.attempts - 1)))
        log.warning("e-mail send failed (%s)", err)
    if not claim.finish(db, EmailOutbox, row, token, **values):
        log.warning("e-mail outbox row lost its claim before finishing; the new owner decides")
    claim.commit_point(db, durable)
    return row.status


def process_email_outbox(db: Session, now: datetime | None = None, limit: int = 100,
                         durable: bool = False) -> dict[str, int]:
    now = now or utcnow()
    stats = {"sent": 0, "retry": 0, "failed": 0, "skipped": 0}
    clock = claim.pass_clock(now)
    for row_id in claim.due_ids(db, EmailOutbox, now, limit):
        row = db.get(EmailOutbox, row_id)
        if row is None:
            continue
        status = send_row(db, row, clock(), durable)  # each row's lease runs from its own claim time
        if status in ("claimed", "sending"):
            continue
        stats["retry" if status == "pending" else status] += 1
    return stats


# ---- digest ----------------------------------------------------------------------------------

def _wants_digest(prefs: NotificationPreference) -> bool:
    return any(isinstance(f, dict) and f.get("email_digest") for f in (prefs.kinds or {}).values())


def digest_text(user_id: str, items: list[NotificationItem], include_body: bool) -> str:
    lines = ["Hello,", "", f"Here is what happened on Agora since your last digest ({len(items)} new):", ""]
    for i in items[:DIGEST_MAX_ITEMS]:
        lines.append(f"- {i.title}")
        if include_body and i.body:
            lines.append(f"  {i.body[:200]}")
    if len(items) > DIGEST_MAX_ITEMS:
        lines.append(f"...and {len(items) - DIGEST_MAX_ITEMS} more in your Agora notifications.")
    return "\n".join(lines) + "\n" + _footer(user_id, False)


def send_digests(db: Session, now: datetime | None = None) -> dict[str, int]:
    """Job (hourly): queue one digest per member per day with the unread items whose kinds have email_digest on."""
    from .service import flags_for

    now = now or utcnow()
    stats = {"queued": 0, "empty": 0, "skipped": 0}
    rows = db.execute(select(NotificationPreference).where(NotificationPreference.email_opt_out.is_(False))).scalars().all()
    for prefs in rows:
        if not _wants_digest(prefs):
            continue
        last = aware(prefs.digest_last_sent_at)
        if (last and now - last < DIGEST_EVERY) or ((aware(prefs.paused_until) or now) > now):
            stats["skipped"] += 1
            continue
        user = db.get(User, prefs.user_id)
        if user is None or not user.email or user.status != "active" or user.is_agent:
            stats["skipped"] += 1
            continue
        since = last or now - timedelta(days=1)
        items = [i for i in db.execute(select(NotificationItem).where(
            NotificationItem.user_id == prefs.user_id, NotificationItem.read_at.is_(None),
            NotificationItem.created_at > since).order_by(NotificationItem.created_at)).scalars()
            if not is_security(i.kind) and flags_for(prefs, i.kind)["email_digest"]]
        prefs.digest_last_sent_at = now
        if not items:
            stats["empty"] += 1
            continue
        subject = f"Your Agora digest: {len(items)} new"
        queue(db, prefs.user_id, "digest", subject, digest_text(prefs.user_id, items, prefs.email_include_body), now)
        stats["queued"] += 1
    db.flush()
    return stats
