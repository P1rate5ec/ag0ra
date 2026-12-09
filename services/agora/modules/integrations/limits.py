"""Rate limits for calls that reach external services on a member's behalf.

- One per-member bucket of PER_MINUTE calls SHARED by author search, identity claim, `/{source}/sync` and the verified
  import (one key per member, not one per route). It sits on the app's shared limiter (core.ratelimit), the same
  pattern as waitlist/limits.py: Redis-backed and shared by every API process when the app's anonymous limiter uses
  Redis (AGORA_REDIS_URL), else in process; the Redis limiter's circuit breaker falls back to the in-process one.
  Keys are HMACs of the member id with a server secret, so no member id is written into Redis.
- A per-member daily cap on syncs (SYNCS_PER_DAY, UTC day), counted in the database (`integrations_sync_quota`), so
  it holds across processes and restarts, and disconnecting a source does not reset it.
"""
from __future__ import annotations

import hashlib
import hmac
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from agora.core.config import get_settings
from agora.core.ids import utcnow
from agora.core.ratelimit import AnonRateLimiter, RedisRateLimiter

PER_MINUTE = 12
SYNCS_PER_DAY = 20
SCOPE = "integrations_lookup"
local = AnonRateLimiter(PER_MINUTE)  # in-process limiter, and the Redis limiter's fallback


class RateLimited(Exception):
    """A limit is used up (the service maps it to 429)."""


def reset() -> None:
    """Tests only: forget the in-process counts."""
    local._hits.clear()


def _secret() -> bytes:
    s = get_settings()
    return hashlib.sha256(b"agora.integrations.ratelimit:" + (s.secrets_key or s.internal_webhook_secret).encode()).digest()


def keyed(user_id: str) -> str:
    return hmac.new(_secret(), f"member:{user_id}".encode(), hashlib.sha256).hexdigest()[:32]


def limiter(app_state: Any) -> Any:
    """The shared Redis limiter when the app has one, else the in-process limiter."""
    shared = getattr(getattr(app_state, "rate_limits", None), "anon", None)
    if not isinstance(shared, RedisRateLimiter):
        return local
    cached = getattr(app_state, "integrations_limiter", None)
    if not isinstance(cached, RedisRateLimiter) or cached.client is not shared.client or cached.per_minute != PER_MINUTE:
        cached = RedisRateLimiter(shared.client, SCOPE, PER_MINUTE, local)
        app_state.integrations_limiter = cached
    return cached


def check(app_state: Any, user_id: str) -> None:
    """Counts one call in the member's shared bucket; raises RateLimited when it is used up."""
    if not limiter(app_state).allow(keyed(user_id)):
        raise RateLimited("too many lookups; wait a minute and try again")


def take_sync(db: Session, user_id: str) -> None:
    """Counts one sync for today; raises RateLimited past SYNCS_PER_DAY. The row is locked (Postgres) so two
    concurrent syncs cannot both take the last slot."""
    from .models import SyncQuota

    today = utcnow().date().isoformat()
    q = select(SyncQuota).where(SyncQuota.user_id == user_id).with_for_update()
    row = db.execute(q).scalar_one_or_none()
    if row is None:
        try:
            with db.begin_nested():
                row = SyncQuota(user_id=user_id, day=today, syncs=0)
                db.add(row)
                db.flush()
        except IntegrityError:  # a concurrent first sync created it
            row = db.execute(q).scalar_one()
    if row.day != today:
        row.day, row.syncs = today, 0
    if row.syncs >= SYNCS_PER_DAY:
        raise RateLimited("you have refreshed your imports many times today; try again tomorrow")
    row.syncs += 1
    db.flush()
