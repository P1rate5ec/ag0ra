"""Functions other modules may call. See README.md.

    from agora.modules.staffaudit import api as staffaudit
    staffaudit.record(db, p, "account.ban", [user_id], ("user", user_id), body.reason)
    return staffaudit.audited(db, p, "favorloops.review_queue", svc.review_queue(db))   # subjects read from result
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any, TypeVar

from sqlalchemy.orm import Session

from agora.core.auth import Principal

from . import service
from .models import StaffAccess
from .service import Resource, two_person_on  # noqa: F401  (re-exported)

T = TypeVar("T")


def record(db: Session, principal: Principal, action: str, subject_ids: Iterable[str | None] = (),
           resource: Resource = None, reason: str = "") -> StaffAccess:
    """Append a staff access row (same transaction as the request). `resource` is (type, id), "type:id" or None.
    Ids in `subject_ids` that are not users are ignored."""
    return service.record(db, principal, action, subject_ids, resource, reason)


def audited(db: Session, principal: Principal, action: str, result: T, resource: Resource = None, reason: str = "",
            subject_ids: Iterable[str | None] = ()) -> T:
    """Record an access whose subjects are the member ids found in `result` (keys like user_id, reporter_id,
    *_user_id) plus `subject_ids`, then return `result` unchanged. Lets a staff route add auditing in one line."""
    subjects = set(service.collect_subject_ids(result)) | {s for s in subject_ids if s}
    service.record(db, principal, action, subjects, resource, reason)
    return result


def break_glass(db: Session, principal: Principal, action: str, subject_ids: Iterable[str], resource: Resource,
                reason: str, grant_id: str | None = None) -> StaffAccess:
    """Call FIRST in any staff route that shows member private content (messages, vault, manuscripts, exports).
    Raises 400 without a reason (>= 10 chars) and, when AGORA_STAFF_TWO_PERSON=1, 403 without an approved,
    unexpired grant (POST /v1/staffaudit/break-glass, approved by a different human staff member)."""
    return service.break_glass(db, principal, action, subject_ids, resource, reason, grant_id)


def accesses_for(db: Session, user_id: str) -> list[dict[str, Any]]:
    """What GET /v1/staffaudit/me returns (for the account export)."""
    return service.for_member(db, user_id)
