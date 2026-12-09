"""When an adult and a younger member (13-17) "share a group" for the protective rule (third-pass audit N2,
hardened after the independent review, safety #4).

A shared group counts only when the younger member chose it and the adult did not manufacture it:
- the group is a lasting group: not self-join (discuss), not an interview, AI room or paper room channel, not archived;
- the younger member's membership began with their own step (created it, accepted an invite, redeemed an invite
  link, or their own join request was approved; `groups.api.membership_origin(...)["chosen"]`), and not through an
  invite or an invite link from that adult;
- and then EITHER
  (1) the younger member let the adult in personally (a direct invite, or approving their join request as a group
      admin; an invite LINK the younger member made does not count, since links can be forwarded), OR
  (2) the tenure path, which must not be something the group's gatekeepers can arrange. The GATEKEEPERS are the
      group's creator, its current admins, and whoever invited the younger member, approved their join request or
      made the invite link they used (never the younger member themselves). The adult counts only if ALL hold:
      a. the adult is not a gatekeeper;
      b. the adult's own membership was not granted by a gatekeeper (invited, added or approved by one) and has a
         recorded origin;
      c. the adult is not connected (accepted connect request) to any gatekeeper; unknown means connected;
      d. the adult was a member at least `ADULT_PRIOR` (default 14 days; AGORA_TEEN_GROUP_ADULT_PRIOR_DAYS) before the
         younger member joined;
      e. the younger member has been in the group at least `MIN_SHARED` (default 72 hours; AGORA_TEEN_GROUP_MIN_HOURS).

Why: the review showed two adult accounts manufacturing reach. A makes a bait group, B joins first, the teen joins
and A approves; 72 hours later B could reach the teen. Under (2) B is out because A (a gatekeeper) let B in, and
because B would have to be unconnected to A and in the group two weeks before the teen. A determined ring of three or
more unconnected accounts who plan weeks ahead can still arrange path (2); that residual risk is documented in
docs/ASSUMPTIONS.md, and every contact a younger member gets stays reportable and blockable.

Memberships with no recorded origin (made before this rule, or by modules that add members directly) never count.
Being connected (an accepted connect request, which the younger member accepted themselves) still allows contact.
"""
from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import groups as core
from agora.core.ids import utcnow
from agora.core.models import Group, GroupMember

NON_COUNTING_KINDS = frozenset({"discuss", "interview", "ai_room", "paper_room"})


def _env_int(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name, str(default))))
    except ValueError:
        return default


def min_shared() -> timedelta:
    return timedelta(hours=_env_int("AGORA_TEEN_GROUP_MIN_HOURS", 72))


def adult_prior() -> timedelta:
    return timedelta(days=_env_int("AGORA_TEEN_GROUP_ADULT_PRIOR_DAYS", 14))


def _aware(dt: datetime | None) -> datetime | None:
    return dt.replace(tzinfo=UTC) if dt is not None and dt.tzinfo is None else dt


def _origins():
    try:
        from agora.modules.groups import api
    except ImportError:
        return None
    return getattr(api, "membership_origin", None)


def _connected_to_any(db: Session, adult_id: str, others: set[str]) -> bool:
    """Fail closed: without the requests module the adult counts as connected (the tenure path then never counts)."""
    if not others:
        return False
    try:
        from agora.modules.requests.api import are_connected
    except ImportError:
        return True
    try:
        return any(are_connected(db, adult_id, o) for o in others)
    except Exception:  # noqa: BLE001
        return True


def gatekeepers(db: Session, g: Group, minor_id: str, minor_origin: dict) -> set[str]:
    """Creator, current admins, and whoever let the younger member in (inviter, approver, link creator)."""
    admins = set(db.execute(select(GroupMember.user_id).where(
        GroupMember.group_id == g.id, GroupMember.left_at.is_(None), GroupMember.role == "admin")).scalars().all())
    out = admins | {g.created_by, minor_origin.get("by_user_id")}
    return {u for u in out if u and u != minor_id}


def _tenure_counts(db: Session, g: Group, adult_id: str, minor_id: str, mine: dict, theirs: dict | None,
                   now: datetime) -> bool:
    keepers = gatekeepers(db, g, minor_id, mine)
    if adult_id in keepers or theirs is None:
        return False  # (a), and (b): an unknown origin never counts
    if theirs.get("by_user_id") in keepers:
        return False  # (b) a gatekeeper let the adult in
    adult_m = core.membership(db, g.id, adult_id)
    a_joined, m_joined = _aware(adult_m.joined_at if adult_m else None), _aware(mine["joined_at"])
    if a_joined is None or m_joined is None or a_joined > m_joined - adult_prior():
        return False  # (d)
    if now - m_joined < min_shared():
        return False  # (e)
    return not _connected_to_any(db, adult_id, keepers)  # (c), last: it is the costliest


def chosen_shared_group(db: Session, adult_id: str, minor_id: str) -> bool:
    origin_of = _origins()
    if origin_of is None:
        return False  # fail closed: without provenance no group counts
    now = _aware(utcnow())
    for g in core.groups_of(db, minor_id):
        if g.kind in NON_COUNTING_KINDS or g.status == "archived" or g.created_by == adult_id:
            continue
        if not core.is_member(db, g.id, adult_id):
            continue
        mine = origin_of(db, g.id, minor_id)
        if not mine or not mine["chosen"] or (mine["via"] == "invite" and mine["by_user_id"] == adult_id):
            continue
        theirs = origin_of(db, g.id, adult_id)
        if (theirs and theirs["via"] in ("invite", "request") and theirs["by_user_id"] == minor_id
                and not theirs.get("link", False)):
            return True  # (1) the younger member let this adult in themselves
        if _tenure_counts(db, g, adult_id, minor_id, mine, theirs, now):
            return True
    return False
