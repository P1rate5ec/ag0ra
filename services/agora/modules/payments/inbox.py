"""Durable webhook inbox (Kimi audit C5): receive -> store -> process -> finalise, each step retryable.

1. `store` verifies the provider signature and writes one `payments_webhook_inbox` row per (provider, event id).
   The route COMMITS that row before doing anything else, so a verified event is never lost.
2. `process` applies a pending row through `checkout.apply_event` inside a savepoint. Success -> `processed`.
   "Not yet" (unknown checkout, refund before payment) or an error -> stays `pending`; the route answers 503 so
   the provider retries too.
3. Retries: the checkout's own commit (side effect "payments.reconcile_checkout"), the provider's redelivery and
   the worker job `payments.process_webhook_inbox` (every minute). After RETRY_WINDOW (Stripe retries for three
   days) or MAX_ATTEMPTS a row becomes `dead`: a dead letter listed for staff at GET /v1/payments/admin/webhooks.
   Amount/currency mismatches (underpayment, wrong currency, oversized refund) are `held` at once for staff review:
   nothing is credited or debited, and the provider gets a 2xx (retrying cannot fix them).
Duplicate deliveries collapse onto one row; a processed row is never applied again.
"""
from __future__ import annotations

import hashlib
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from agora.core import sideeffects
from agora.core.errors import NotFound
from agora.core.ids import utcnow

from .models import WebhookInbox
from .providers import get_provider

log = logging.getLogger("agora.payments")
APPLIED_KINDS = ("paid", "expired", "refunded")
RETRY_WINDOW = timedelta(days=3)
MAX_ATTEMPTS = 200
NEEDS_HUMAN = ("amount_mismatch", "currency_mismatch")


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def store(db: Session, provider_name: str, body: bytes, headers: dict[str, str]) -> WebhookInbox:
    """Verify and record a webhook (idempotent per provider event id). Raises WebhookError on a bad signature."""
    try:
        provider = get_provider(provider_name)
    except LookupError as exc:
        raise NotFound("provider not configured") from exc
    ev = provider.parse_webhook(body, headers)
    event_id = (ev.event_id or "")[:200] or "body:" + hashlib.sha256(body).hexdigest()
    q = select(WebhookInbox).where(WebhookInbox.provider == provider_name, WebhookInbox.event_id == event_id)
    row = db.execute(q).scalar_one_or_none()
    if row is not None:
        return row
    applied = ev.kind in APPLIED_KINDS
    row = WebhookInbox(provider=provider_name, event_id=event_id, kind=ev.kind if applied else "ignored",
                       raw_type=(ev.raw_type or "")[:64], checkout_id=(ev.checkout_id or "")[:64],
                       provider_ref=(ev.provider_ref or "")[:200],
                       amount_minor=int(ev.amount_minor) if ev.amount_minor is not None else None,
                       currency=(ev.currency or "")[:8], status="pending" if applied else "ignored",
                       result="" if applied else "ignored", attempts=0, received_at=utcnow())
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError:  # a concurrent delivery of the same event stored it first
        return db.execute(q).scalar_one()
    return row


def process(db: Session, row_id: str, now: datetime | None = None) -> WebhookInbox:
    """Apply one inbox row if still pending. Never raises for a business error: the row records it."""
    from .checkout import apply_event

    now = now or utcnow()
    row = db.execute(select(WebhookInbox).where(WebhookInbox.id == row_id).with_for_update()).scalar_one()
    if row.status != "pending":
        return row
    row.attempts += 1
    result: str | None
    try:
        with db.begin_nested():
            result = apply_event(db, row)
    except Exception as exc:
        log.exception("payments webhook processing failed (inbox=%s)", row.id)
        row.last_error, result = type(exc).__name__[:200], None
    if result in NEEDS_HUMAN:
        row.status, row.result, row.last_error = "held", result, result
        log.error("payments webhook held for staff review: %s (inbox=%s)", result, row.id)
    elif result is not None:
        row.status, row.result, row.processed_at, row.last_error = "processed", result[:32], now, ""
    elif now - _aware(row.received_at) >= RETRY_WINDOW or row.attempts >= MAX_ATTEMPTS:
        row.status = "dead"
        log.error("payments webhook dead-lettered after %s attempts: %s (inbox=%s)", row.attempts, row.last_error,
                  row.id)
    db.flush()
    return row


def response(row: WebhookInbox) -> tuple[int, dict]:
    """HTTP answer for the provider. 2xx only once the event is stored AND settled (applied, ignored or
    dead-lettered for staff); 503 while it is pending, so the provider keeps retrying as a second safety net."""
    if row.status == "processed":
        return 200, {"status": row.result}
    if row.status == "ignored":
        return 200, {"status": "ignored"}
    if row.status == "dead":
        return 200, {"status": "dead_letter"}
    if row.status == "held":
        return 200, {"status": "held_for_review"}
    return 503, {"status": "pending", "reason": row.last_error or "retry", "retry": True}


def reconcile_checkout(db: Session, checkout_id: str) -> int:
    """Apply pending inbox rows that belong to this checkout (by id or provider ref). Returns rows processed."""
    from .models import Checkout

    c = db.get(Checkout, checkout_id)
    if c is None:
        return 0
    conds = [WebhookInbox.checkout_id == c.id]
    if c.provider_ref:
        conds.append(WebhookInbox.provider_ref == c.provider_ref)
    ids = db.execute(select(WebhookInbox.id).where(WebhookInbox.provider == c.provider, WebhookInbox.status == "pending",
                                                   or_(*conds)).order_by(WebhookInbox.received_at)).scalars().all()
    for rid in ids:
        process(db, rid)
    return len(ids)


@sideeffects.handler("payments.reconcile_checkout")
def _reconcile_after_commit(db: Session, payload: dict) -> None:
    reconcile_checkout(db, str(payload.get("checkout_id", "")))


def process_pending(db: Session, now: datetime | None = None, limit: int = 500) -> dict:
    """Worker job: retry every pending row (oldest first), each in its own savepoint and commit point."""
    from agora.jobs import each_item

    now = now or utcnow()
    ids = db.execute(select(WebhookInbox.id).where(WebhookInbox.status == "pending")
                     .order_by(WebhookInbox.received_at).limit(limit)).scalars().all()
    for rid in ids:
        with each_item(db, f"payments webhook {rid}"):
            process(db, rid, now)
    counts: dict[str, int] = {}
    for rid in ids:
        r = db.get(WebhookInbox, rid)
        if r is not None:
            counts[r.status] = counts.get(r.status, 0) + 1
    return {"rows": len(ids), **counts}


def retry_dead(db: Session, row_id: str) -> WebhookInbox:
    """Staff: put a dead-lettered or held row back to pending (after fixing the cause) and process it now."""
    row = db.get(WebhookInbox, row_id)
    if row is None:
        raise NotFound("webhook not found")
    if row.status in ("dead", "held"):
        row.status, row.received_at, row.attempts = "pending", utcnow(), 0
        db.flush()
    return process(db, row.id)


def inbox_dict(r: WebhookInbox) -> dict:
    return {"id": r.id, "provider": r.provider, "event_id": r.event_id, "kind": r.kind, "raw_type": r.raw_type,
            "checkout_id": r.checkout_id, "provider_ref": r.provider_ref, "amount_minor": r.amount_minor,
            "currency": r.currency, "status": r.status, "result": r.result, "attempts": r.attempts,
            "last_error": r.last_error, "received_at": r.received_at.isoformat(),
            "processed_at": r.processed_at.isoformat() if r.processed_at else None}
