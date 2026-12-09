"""Where sign-in alerts get Keycloak's events from (third-pass audit N16).

Before this, alerts depended on a Keycloak event-listener SPI posting to /v1/account/keycloak/events, which was
never installed, while the security page said "Sign-in alerts are on". Now:
- `poll` (worker job security.poll_keycloak_events, every minute) reads the realm's stored user events through the
  admin API Agora already uses (no plugin needed) and hands each new one to the account module's event handling
  (account.api.handle_keycloak_event), exactly like the webhook would: LOGIN -> new-sign-in alert, credential
  changes -> notice, REGISTER and DELETE_ACCOUNT -> account provisioning / erasure.
- the webhook stays supported (an SPI can still be installed); each verified call marks the "webhook" feed as working.
- `alerts_active` tells the security page the truth: on only when a feed worked recently.
The cursor (`cursor_ms`, newest event time handled) only moves forward; events with the same millisecond as the
cursor are re-read and skipped by Keycloak event id (kept for the last poll only), so nothing is alerted twice.
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.ids import utcnow

from . import keycloak
from .models import KeycloakEventFeed

log = logging.getLogger("agora.security.eventfeed")
PAGE = 100
MAX_PAGES = 20
POLL_FRESH = timedelta(minutes=15)  # the poll runs every minute; older than this = not working
WEBHOOK_FRESH = timedelta(days=30)  # a webhook only calls when something happens
FIRST_RUN_LOOKBACK = timedelta(minutes=10)  # first run: do not alert on a week of stored history


def _feed(db: Session, source: str) -> KeycloakEventFeed:
    row = db.execute(select(KeycloakEventFeed).where(KeycloakEventFeed.source == source)).scalar_one_or_none()
    if row is None:
        row = KeycloakEventFeed(source=source, cursor_ms=0, last_error="")
        db.add(row)
        db.flush()
    return row


def _aware(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def mark_ok(db: Session, source: str) -> None:
    row = _feed(db, source)
    row.last_ok_at, row.last_error = utcnow(), ""
    db.flush()


def alerts_active(db: Session, now: datetime | None = None) -> bool:
    now = now or utcnow()
    for source, fresh in (("poll", POLL_FRESH), ("webhook", WEBHOOK_FRESH)):
        row = db.execute(select(KeycloakEventFeed).where(KeycloakEventFeed.source == source)).scalar_one_or_none()
        if row is not None and row.last_ok_at is not None and now - _aware(row.last_ok_at) <= fresh:
            return True
    return False


def _fetch_new(admin: keycloak.KeycloakAdminLike, cursor_ms: int) -> list[dict[str, Any]]:
    date_from = datetime.fromtimestamp(cursor_ms / 1000, UTC).date().isoformat()
    out: list[dict[str, Any]] = []
    for page in range(MAX_PAGES):
        batch = admin.list_events(date_from, page * PAGE, PAGE)
        newer = [e for e in batch if isinstance(e.get("time"), int) and e["time"] >= cursor_ms]
        out.extend(newer)
        if len(batch) < PAGE or len(newer) < len(batch):  # reached events at or before the cursor
            break
    return sorted(out, key=lambda e: e["time"])


def poll(db: Session, now: datetime | None = None) -> dict[str, int]:
    """Job body. Returns {"handled": n, "skipped": m}. No-op (and alerts stay "off") when Keycloak's admin API is
    not configured. Failures are recorded on the feed row and retried next minute; the cursor does not move."""
    if not keycloak.is_configured():
        return {"handled": 0, "skipped": 0}
    from agora.modules.account import api as account

    now = now or utcnow()
    row = _feed(db, "poll")
    if not row.cursor_ms:
        row.cursor_ms = int((now - FIRST_RUN_LOOKBACK).timestamp() * 1000)
    try:
        items = _fetch_new(keycloak.get_admin(), row.cursor_ms)
    except keycloak.KeycloakUnavailable as exc:
        row.last_error = str(exc)[:120]
        db.flush()
        log.warning("keycloak event poll failed: %s", row.last_error)
        return {"handled": 0, "skipped": 0}
    seen = set(row.seen_ids or [])
    handled = skipped = 0
    for ev in items:
        eid = str(ev.get("id") or f"{ev.get('time')}:{ev.get('userId')}:{ev.get('type')}")
        if ev["time"] == row.cursor_ms and eid in seen:
            skipped += 1
            continue
        try:
            with db.begin_nested():
                account.handle_keycloak_event(db, ev)
            handled += 1
        except Exception:  # noqa: BLE001 - one bad event (unknown user, bad shape) must not stall the feed
            skipped += 1
            log.warning("keycloak event %s skipped", ev.get("type"))
        if ev["time"] > row.cursor_ms:
            row.cursor_ms, seen = ev["time"], set()
        seen.add(eid)
    row.seen_ids = sorted(seen)[-200:]
    row.last_ok_at, row.last_error = now, ""
    db.flush()
    return {"handled": handled, "skipped": skipped}
