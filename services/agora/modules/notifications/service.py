"""Notification storage, preferences, quiet hours, devices, and the push outbox."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from agora.core.errors import BadRequest, NotFound
from agora.core.ids import utcnow

from . import mail, providers, webpush
from .models import EmailOutbox, NotificationItem, NotificationPreference, PushDevice, PushOutbox

PLATFORMS = ("ios", "android", "web")
DEFAULT_FLAGS = {"in_app": True, "push": True, "email_digest": False}
MAX_ATTEMPTS = 6
BACKOFF_BASE_SECONDS = 30
PAUSE_CHOICES = {"1h": timedelta(hours=1), "8h": timedelta(hours=8), "24h": timedelta(hours=24), "forever": None}
PAUSED_FOREVER = datetime(9999, 1, 1, tzinfo=UTC)  # "until I turn them back on"


# ---- preferences -----------------------------------------------------------------------------

def get_prefs(db: Session, user_id: str) -> NotificationPreference:
    row = db.execute(select(NotificationPreference).where(NotificationPreference.user_id == user_id)).scalar_one_or_none()
    if row is None:
        row = NotificationPreference(user_id=user_id, kinds={}, timezone="UTC", push_include_body=False)
        db.add(row)
        db.flush()
    return row


def _valid_hhmm(v: str | None) -> bool:
    if v is None:
        return True
    try:
        datetime.strptime(v, "%H:%M")
        return True
    except ValueError:
        return False


def update_prefs(db: Session, user_id: str, *, kinds: dict | None = None, quiet_start: str | None = None,
                 quiet_end: str | None = None, timezone_name: str | None = None,
                 push_include_body: bool | None = None, clear_quiet: bool = False,
                 email_include_body: bool | None = None, email_opt_out: bool | None = None) -> NotificationPreference:
    row = get_prefs(db, user_id)
    if kinds is not None:
        clean = {}
        for k, flags in kinds.items():
            clean[str(k)[:64]] = {f: bool(flags[f]) for f in DEFAULT_FLAGS if f in flags}
        row.kinds = {**(row.kinds or {}), **clean}
    if not (_valid_hhmm(quiet_start) and _valid_hhmm(quiet_end)):
        raise BadRequest("quiet hours must be HH:MM")
    if clear_quiet:
        row.quiet_start = row.quiet_end = None
    else:
        if quiet_start is not None:
            row.quiet_start = quiet_start
        if quiet_end is not None:
            row.quiet_end = quiet_end
    if timezone_name is not None:
        try:
            ZoneInfo(timezone_name)
        except Exception as exc:
            raise BadRequest("unknown timezone") from exc
        row.timezone = timezone_name
    if push_include_body is not None:
        row.push_include_body = push_include_body
    if email_include_body is not None:
        row.email_include_body = email_include_body
    if email_opt_out is not None:
        row.email_opt_out = email_opt_out
    db.flush()
    return row


def set_pause(db: Session, user_id: str, duration: str | None, now: datetime | None = None) -> NotificationPreference:
    """Pause all (except security.*) for 1h, 8h, 24h or "forever" (until turned back on); None/"off" resumes."""
    row = get_prefs(db, user_id)
    if duration in (None, "off"):
        row.paused_until = None
    elif duration in PAUSE_CHOICES:
        span = PAUSE_CHOICES[duration]
        row.paused_until = PAUSED_FOREVER if span is None else (now or utcnow()) + span
    else:
        raise BadRequest("pause must be 1h, 8h, 24h, forever or off")
    db.flush()
    return row


def paused_until(prefs: NotificationPreference | None, now: datetime) -> datetime | None:
    until = mail.aware(prefs.paused_until) if prefs else None
    return until if until and until > now else None


def unsubscribe(db: Session, user_id: str) -> NotificationPreference:
    """One-click e-mail unsubscribe: no more digests. Security notices about the account are still sent."""
    return update_prefs(db, user_id, email_opt_out=True)


def flags_for(prefs: NotificationPreference | None, kind: str) -> dict[str, bool]:
    """Most specific match wins: exact kind, then dotted prefixes ("chat.message" -> "chat"), then "*"."""
    kinds = (prefs.kinds if prefs else None) or {}
    parts = kind.split(".")
    keys = [".".join(parts[:i]) for i in range(len(parts), 0, -1)] + ["*"]
    out = dict(DEFAULT_FLAGS)
    for key in reversed(keys):  # least specific first, more specific overrides
        out.update(kinds.get(key, {}))
    return out


def quiet_until(now: datetime, prefs: NotificationPreference | None) -> datetime | None:
    """If `now` is inside the user's quiet hours (local time), the UTC time they end; else None."""
    if not prefs or not prefs.quiet_start or not prefs.quiet_end or prefs.quiet_start == prefs.quiet_end:
        return None
    try:
        tz = ZoneInfo(prefs.timezone or "UTC")
    except Exception:  # noqa: BLE001
        tz = ZoneInfo("UTC")
    local = now.astimezone(tz)
    sh, sm = map(int, prefs.quiet_start.split(":"))
    eh, em = map(int, prefs.quiet_end.split(":"))
    start = local.replace(hour=sh, minute=sm, second=0, microsecond=0)
    end = local.replace(hour=eh, minute=em, second=0, microsecond=0)
    if start < end:  # same-day window
        inside = start <= local < end
    else:  # overnight window
        inside = local >= start or local < end
        if local >= start:
            end += timedelta(days=1)
    return end.astimezone(UTC) if inside else None


# ---- items -----------------------------------------------------------------------------------

def deliver(db: Session, user_id: str, kind: str, title: str, body: str = "", data: dict | None = None,
            source: str = "agora", ref: str | None = None, now: datetime | None = None,
            immediate: bool = False) -> NotificationItem | None:
    """Store (if in-app is on) and enqueue push (if push is on). Returns the stored item, if any.

    Pause skips push; quiet hours defer it. `security.*` kinds ignore both and are also e-mailed at once.
    `immediate` (the member's own test notification) ignores both too."""
    now = now or utcnow()
    if ref and db.execute(select(NotificationItem.id).where(
            NotificationItem.user_id == user_id, NotificationItem.ref == ref)).first():
        return None
    prefs = get_prefs(db, user_id)
    flags = flags_for(prefs, kind)
    item = None
    if flags["in_app"]:
        item = NotificationItem(user_id=user_id, kind=kind[:64], title=title[:300], body=body or "",
                                data=data or {}, source=source, ref=ref, created_at=now)
        db.add(item)
        db.flush()
    urgent = immediate or mail.is_security(kind)
    if flags["push"] and (urgent or paused_until(prefs, now) is None):
        message = {"title": title[:300], "kind": kind, "item_id": item.id if item else None}
        if prefs.push_include_body and body:
            message["body"] = body[:200]
        db.add(PushOutbox(user_id=user_id, item_id=item.id if item else None, message=message,
                          next_attempt_at=now if urgent else (quiet_until(now, prefs) or now)))
        db.flush()
    if mail.is_security(kind):
        mail.queue_security(db, user_id, kind, title, body, now)
    return item


def list_items(db: Session, user_id: str, *, unread_only: bool = False, limit: int = 30,
               before: datetime | None = None) -> list[NotificationItem]:
    stmt = select(NotificationItem).where(NotificationItem.user_id == user_id)
    if unread_only:
        stmt = stmt.where(NotificationItem.read_at.is_(None))
    if before:
        stmt = stmt.where(NotificationItem.created_at < before)
    return list(db.execute(stmt.order_by(NotificationItem.created_at.desc(), NotificationItem.id)
                           .limit(max(1, min(limit, 100)))).scalars())


def unread_count(db: Session, user_id: str) -> int:
    return db.execute(select(func.count()).select_from(NotificationItem).where(
        NotificationItem.user_id == user_id, NotificationItem.read_at.is_(None))).scalar_one()


def mark_read(db: Session, user_id: str, item_id: str) -> NotificationItem:
    item = db.get(NotificationItem, item_id)
    if item is None or item.user_id != user_id:
        raise NotFound("notification not found")
    if item.read_at is None:
        item.read_at = utcnow()
        db.flush()
    return item


def mark_all_read(db: Session, user_id: str) -> int:
    res = db.execute(update(NotificationItem).where(
        NotificationItem.user_id == user_id, NotificationItem.read_at.is_(None)).values(read_at=utcnow()))
    return res.rowcount or 0


# ---- devices ---------------------------------------------------------------------------------

def register_device(db: Session, user_id: str, platform: str, token: str, app_version: str = "") -> PushDevice:
    if platform not in PLATFORMS:
        raise BadRequest("platform must be ios, android or web")
    token = token.strip()
    if not token:
        raise BadRequest("token required")
    if platform == "web":  # a browser subscription: only known push services (we POST to the endpoint)
        try:
            token = webpush.normalize_subscription(json.loads(token))
        except (ValueError, TypeError, AttributeError) as exc:
            raise BadRequest(str(exc) if isinstance(exc, webpush.SubscriptionError) else "bad web push subscription") from exc
        sub_endpoint = json.loads(token)["endpoint"]
        db.execute(delete(PushDevice).where(PushDevice.token.startswith(webpush.endpoint_prefix(sub_endpoint), autoescape=True),
                                            PushDevice.token != token))
    dev = db.execute(select(PushDevice).where(PushDevice.token == token)).scalar_one_or_none()
    if dev is None:
        dev = PushDevice(user_id=user_id, platform=platform, token=token, app_version=app_version[:32])
        db.add(dev)
    else:  # same token (re-install, or a different user signed in on this phone): move it, never duplicate
        dev.user_id, dev.platform, dev.app_version = user_id, platform, app_version[:32]
        dev.last_seen_at = utcnow()
    db.flush()
    return dev


def remove_web_subscription(db: Session, user_id: str, endpoint: str) -> bool:
    res = db.execute(delete(PushDevice).where(
        PushDevice.user_id == user_id, PushDevice.platform == "web",
        PushDevice.token.startswith(webpush.endpoint_prefix(endpoint), autoescape=True)))
    return bool(res.rowcount)


def remove_device(db: Session, user_id: str, token: str) -> bool:
    res = db.execute(delete(PushDevice).where(PushDevice.user_id == user_id, PushDevice.token == token))
    return bool(res.rowcount)


def devices_of(db: Session, user_id: str) -> list[PushDevice]:
    return list(db.execute(select(PushDevice).where(PushDevice.user_id == user_id)
                           .order_by(PushDevice.created_at)).scalars())


# ---- outbox ----------------------------------------------------------------------------------

def to_push_message(message: dict) -> providers.PushMessage:
    data = {"kind": str(message.get("kind") or "")}
    if message.get("item_id"):
        data["item_id"] = str(message["item_id"])
    return providers.PushMessage(title=message.get("title", ""), body=message.get("body", ""), data=data)


def process_outbox(db: Session, now: datetime | None = None, limit: int = 200,
                   user_id: str | None = None) -> dict[str, int]:
    """Send due pushes. Retries transient failures with exponential backoff; prunes dead tokens."""
    now = now or utcnow()
    stats = {"sent": 0, "retry": 0, "failed": 0, "no_devices": 0, "pruned": 0}
    q = select(PushOutbox).where(PushOutbox.status == "pending", PushOutbox.next_attempt_at <= now)
    if user_id:
        q = q.where(PushOutbox.user_id == user_id)
    due = db.execute(q.order_by(PushOutbox.next_attempt_at).limit(limit)).scalars().all()
    for row in due:
        devs = {d.id: d for d in devices_of(db, row.user_id)}
        todo = [d for d in (row.remaining if row.remaining is not None else list(devs)) if d in devs]
        if not todo:
            row.status = "no_devices" if row.remaining is None else "sent"
            stats["no_devices" if row.status == "no_devices" else "sent"] += 1
            continue
        msg = to_push_message(row.message)
        left: list[str] = []
        for dev_id in todo:
            dev = devs[dev_id]
            res = providers.provider_for(dev.platform).send(dev.token, msg)
            if res.status == providers.OK:
                continue
            if res.status == providers.UNREGISTERED:
                db.delete(dev)
                stats["pruned"] += 1
            elif res.status == providers.TRANSIENT:
                left.append(dev_id)
                row.last_error = res.detail[:300]
            else:
                row.last_error = res.detail[:300]
        row.attempts += 1
        row.remaining = left
        if not left:
            row.status = "sent"
            stats["sent"] += 1
        elif row.attempts >= MAX_ATTEMPTS:
            row.status = "failed"
            stats["failed"] += 1
        else:
            row.next_attempt_at = now + timedelta(seconds=BACKOFF_BASE_SECONDS * 2 ** (row.attempts - 1))
            stats["retry"] += 1
    db.flush()
    return stats


def purge_user(db: Session, user_id: str) -> None:
    for model in (NotificationItem, NotificationPreference, PushDevice, PushOutbox, EmailOutbox):
        db.execute(delete(model).where(model.user_id == user_id))


def send_test(db: Session, user_id: str) -> dict[str, int]:
    """The member's own test: stored in-app and pushed at once to their devices (ignores pause and quiet hours)."""
    deliver(db, user_id, "system.test", "Test notification from Agora",
            "If you can see this, notifications reach this device.", immediate=True)
    stats = process_outbox(db, user_id=user_id)
    return {"devices": len(devices_of(db, user_id)), "sent": stats["sent"]}
