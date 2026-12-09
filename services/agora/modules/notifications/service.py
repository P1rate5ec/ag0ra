"""Notification storage, preferences, quiet hours, devices, and the push outbox."""
from __future__ import annotations

import base64
import binascii
import json
import logging
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from agora.core.errors import BadRequest, NotFound
from agora.core.ids import utcnow

from . import claim, mail, providers, webpush
from .models import EmailOutbox, NotificationItem, NotificationPreference, PushDevice, PushOutbox
from .pushprivacy import GENERIC_PUSH_TITLES, generic_title, prune_items, push_payload, relay_payload  # noqa: F401

log = logging.getLogger("agora.notifications")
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
        try:  # user_id is unique: a concurrent first notification may have created it
            with db.begin_nested():
                db.add(row)
                db.flush()
        except IntegrityError:
            row = db.execute(select(NotificationPreference)
                             .where(NotificationPreference.user_id == user_id)).scalar_one()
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
        try:  # (user_id, ref) is unique: a concurrent creator of the same reference wins, this one is a replay
            with db.begin_nested():
                db.add(item)
                db.flush()
        except IntegrityError:
            if not ref:
                raise
            return None
    urgent = immediate or mail.is_security(kind)
    if flags["push"] and (urgent or paused_until(prefs, now) is None):
        message = push_payload(prefs, kind, title, body, item.id if item else None, own_test=immediate)
        db.add(PushOutbox(user_id=user_id, item_id=item.id if item else None, message=message,
                          next_attempt_at=now if urgent else (quiet_until(now, prefs) or now)))
        db.flush()
    if mail.is_security(kind):
        mail.queue_security(db, user_id, kind, title, body, now)
    return item


def encode_cursor(item: NotificationItem) -> str:
    """Opaque keyset cursor for the item: its (created_at, id), so equal timestamps never skip or repeat items."""
    raw = f"{item.created_at.isoformat()}|{item.id}".encode()
    return "c1." + base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def decode_cursor(value: str) -> tuple[datetime, str | None]:
    """A cursor from `encode_cursor`, or (older clients) a bare ISO timestamp meaning "created before this"."""
    if value.startswith("c1."):
        try:
            body = value[3:]
            stamp, _, item_id = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)).decode().partition("|")
            return datetime.fromisoformat(stamp), item_id or None
        except (ValueError, binascii.Error, UnicodeDecodeError) as exc:
            raise BadRequest("bad cursor") from exc
    for text in (value, value[::-1].replace(" ", "+", 1)[::-1]):  # an unencoded "+00:00" arrives as " 00:00"
        try:
            return datetime.fromisoformat(text), None
        except ValueError:
            continue
    raise BadRequest("bad cursor")


def list_items(db: Session, user_id: str, *, unread_only: bool = False, limit: int = 30,
               before: datetime | None = None, cursor: str | None = None) -> list[NotificationItem]:
    """Newest first, ordered by (created_at, id) descending. `cursor` (from `encode_cursor`, or a legacy ISO
    timestamp) continues after the last item of the previous page; `before` is the legacy timestamp filter."""
    stmt = select(NotificationItem).where(NotificationItem.user_id == user_id)
    if unread_only:
        stmt = stmt.where(NotificationItem.read_at.is_(None))
    after_id: str | None = None
    if cursor:
        before, after_id = decode_cursor(cursor)
    if before is not None:
        if db.get_bind().dialect.name == "sqlite":  # SQLite stores naive UTC; compare like with like
            before = before.astimezone(UTC).replace(tzinfo=None) if before.tzinfo else before
        if after_id:
            stmt = stmt.where(or_(NotificationItem.created_at < before,
                                  and_(NotificationItem.created_at == before, NotificationItem.id < after_id)))
        else:
            stmt = stmt.where(NotificationItem.created_at < before)
    return list(db.execute(stmt.order_by(NotificationItem.created_at.desc(), NotificationItem.id.desc())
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

def to_push_message(message: dict, key: str = "") -> providers.PushMessage:
    data = {"kind": str(message.get("kind") or "")}
    if message.get("item_id"):
        data["item_id"] = str(message["item_id"])
    return providers.PushMessage(title=message.get("title", ""), body=message.get("body", ""), data=data,
                                 collapse_id=key)


def process_outbox(db: Session, now: datetime | None = None, limit: int = 200,
                   user_id: str | None = None, durable: bool = False) -> dict[str, int]:
    """Send due pushes (`durable`: the worker job, which commits per row). Each row is claimed first (claim.py: one sender per row, lease for crashed senders);
    retries transient failures with exponential backoff; prunes dead tokens."""
    now = now or utcnow()
    stats = {"sent": 0, "retry": 0, "failed": 0, "no_devices": 0, "pruned": 0}
    where = [PushOutbox.user_id == user_id] if user_id else []
    clock = claim.pass_clock(now)
    for row_id in claim.due_ids(db, PushOutbox, now, limit, *where):
        _send_one(db, row_id, clock(), stats, durable)  # each row's lease runs from its own claim time
    db.flush()
    return stats


def _send_one(db: Session, row_id: str, now: datetime, stats: dict[str, int], durable: bool) -> None:
    row = claim.claim(db, PushOutbox, row_id, now)
    if row is None:  # another sender has it, or it is no longer due
        return
    token = row.claimed_by
    if row.attempts > MAX_ATTEMPTS:  # claimed again after senders kept dying mid-send: give up
        claim.finish(db, PushOutbox, row, token, status="failed", last_error="sender lease expired")
        stats["failed"] += 1
        claim.commit_point(db, durable)
        return
    claim.commit_point(db, durable)  # the claim is durable before any provider call
    devs = {d.id: d for d in devices_of(db, row.user_id)}
    todo = [d for d in (row.remaining if row.remaining is not None else list(devs)) if d in devs]
    if not todo:
        status = "no_devices" if row.remaining is None else "sent"
        if claim.finish(db, PushOutbox, row, token, status=status):
            stats[status] += 1
        claim.commit_point(db, durable)
        return
    msg = to_push_message(row.message, key=row.id)
    left: list[str] = []
    last_error = row.last_error
    for dev_id in todo:
        dev = devs[dev_id]
        res = providers.provider_for(dev.platform).send(dev.token, msg)
        if res.status == providers.OK:
            continue
        if res.status == providers.UNREGISTERED:
            db.delete(dev)
            stats["pruned"] += 1
        else:
            last_error = res.detail[:300]
            if res.status == providers.TRANSIENT:
                left.append(dev_id)
    values: dict = {"remaining": left, "last_error": last_error}
    if not left:
        values["status"], outcome = "sent", "sent"
    elif row.attempts >= MAX_ATTEMPTS:
        values["status"], outcome = "failed", "failed"
    else:
        values.update(status="pending", next_attempt_at=now + timedelta(seconds=BACKOFF_BASE_SECONDS * 2 ** (row.attempts - 1)))
        outcome = "retry"
    if claim.finish(db, PushOutbox, row, token, **values):
        stats[outcome] += 1
    else:
        log.warning("push outbox row lost its claim before finishing; the new owner decides")
    claim.commit_point(db, durable)


def purge_user(db: Session, user_id: str) -> None:
    for model in (NotificationItem, NotificationPreference, PushDevice, PushOutbox, EmailOutbox):
        db.execute(delete(model).where(model.user_id == user_id))


def send_test(db: Session, user_id: str) -> dict[str, int]:
    """The member's own test: stored in-app and pushed at once to their devices (ignores pause and quiet hours)."""
    deliver(db, user_id, "system.test", "Test notification from Agora",
            "If you can see this, notifications reach this device.", immediate=True)
    stats = process_outbox(db, user_id=user_id)
    return {"devices": len(devices_of(db, user_id)), "sent": stats["sent"]}
