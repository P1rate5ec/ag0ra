"""Time-zone-aware slot picking for journal clubs, plus the `schedule_due_sessions` job."""
from __future__ import annotations

import calendar
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import groups
from agora.core.ids import new_id
from agora.core.notify import notify

from . import meeting
from .clubs import pick_paper
from .models import ClubPaper, ClubSession, JournalClub

SLOT_MIN = 30
SCHEDULE_LEAD = timedelta(days=7)
REMINDERS = (("24h", timedelta(hours=24)), ("1h", timedelta(hours=1)))


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def member_zone(db: Session, user_id: str) -> ZoneInfo:
    try:
        from agora.modules.profile.api import get_profile

        name = (get_profile(db, user_id) or {}).get("timezone")
        if name:
            return ZoneInfo(str(name))
    except Exception:  # noqa: BLE001, S110 - unknown zone name falls back to UTC
        pass
    return ZoneInfo("UTC")


def add_interval(dt: datetime, cadence: str) -> datetime:
    if cadence == "weekly":
        return dt + timedelta(days=7)
    if cadence == "biweekly":
        return dt + timedelta(days=14)
    month = dt.month % 12 + 1
    year = dt.year + (dt.month == 12)
    day = min(dt.day, calendar.monthrange(year, month)[1])
    return dt.replace(year=year, month=month, day=day)


def in_waking_hours(slot: datetime, minutes: int, zone: ZoneInfo, wake_start: float, wake_end: float) -> bool:
    """True if the whole session [slot, slot+minutes) falls inside waking hours on one local day (DST-safe)."""
    ls = slot.astimezone(zone)
    le = (slot + timedelta(minutes=minutes)).astimezone(zone)
    if ls.date() != le.date():
        return False
    start_h = ls.hour + ls.minute / 60
    end_h = le.hour + le.minute / 60
    return start_h >= wake_start and end_h <= wake_end


def pick_slot(zones: dict[str, ZoneInfo], window_start: datetime, window_days: int, minutes: int, wake_start: float,
              wake_end: float, burden: dict[str, int]) -> tuple[datetime, list[str], list[str]]:
    """Best slot: maximises weighted attendance (weight 1 + times previously left out, so the burden rotates),
    earliest slot wins ties."""
    start = _aware(window_start).astimezone(UTC).replace(second=0, microsecond=0)
    start += timedelta(minutes=(-(start.minute % SLOT_MIN)) % SLOT_MIN)
    best: tuple[float, datetime, list[str], list[str]] | None = None
    for i in range(window_days * 24 * 60 // SLOT_MIN):
        slot = start + timedelta(minutes=SLOT_MIN * i)
        fit = [u for u, z in zones.items() if in_waking_hours(slot, minutes, z, wake_start, wake_end)]
        score = sum(1 + burden.get(u, 0) for u in fit)
        if best is None or score > best[0]:
            best = (score, slot, fit, [u for u in zones if u not in fit])
    assert best is not None
    return best[1], best[2], best[3]


def schedule_next(db: Session, club: JournalClub, now: datetime) -> ClubSession | None:
    members = groups.member_ids(db, club.group_id, humans_only=True)
    if not members:
        return None
    last = db.execute(select(ClubSession).where(ClubSession.club_id == club.id).order_by(ClubSession.start_at.desc()).limit(1)
                      ).scalar_one_or_none()
    base = add_interval(_aware(last.start_at), club.cadence) if last else _aware(club.start_after or now)
    window_start = max(base, now + timedelta(hours=1))
    zones = {u: member_zone(db, u) for u in members}
    burden = {k: int(v) for k, v in (club.burden or {}).items()}
    slot, fit, missed = pick_slot(zones, window_start, club.window_days, club.duration_min, club.wake_start,
                                  club.wake_end, burden)
    new_burden = dict(burden)
    for u in missed:
        new_burden[u] = new_burden.get(u, 0) + 1
    club.burden = new_burden
    paper = pick_paper(db, club.id)
    if paper:
        paper.status = "chosen"
    sid = new_id()
    jitsi = meeting.link(sid)  # token-free Agora link; the meet module signs a join URL per member when opened
    sess = ClubSession(id=sid, club_id=club.id, group_id=club.group_id, start_at=slot,
                       end_at=slot + timedelta(minutes=club.duration_min), jitsi_url=jitsi,
                       paper_id=paper.id if paper else None, fit_user_ids=fit, missed_user_ids=missed,
                       reminders=[lb for lb, d in REMINDERS if slot - d <= now])  # already inside the window: no echo
    db.add(sess)
    db.flush()
    topic_line = f"Paper: {paper.title} ({paper.url})" if paper else "No paper queued yet: add one and vote."
    groups.post_to_group(db, club.group_id, f"**Next {club.name} session** at {slot.strftime('%Y-%m-%d %H:%M')} UTC\n"
                         f"{topic_line}\nJoin: {jitsi}", topic="Journal club")
    for u in members:
        local = slot.astimezone(zones[u]).strftime("%a %d %b %H:%M %Z")
        notify(db, u, "club_session_scheduled", f"{club.name}: next session {local}", topic_line,
               {"club_id": club.id, "session_id": sess.id, "group_id": club.group_id})
    return sess


def _send_reminders(db: Session, club: JournalClub, sess: ClubSession, now: datetime) -> int:
    sent = 0
    start = _aware(sess.start_at)
    for label, delta in REMINDERS:
        if label in (sess.reminders or []) or not (start - delta <= now < start):
            continue
        paper = db.get(ClubPaper, sess.paper_id) if sess.paper_id else None
        for u in groups.member_ids(db, club.group_id, humans_only=True):
            local = start.astimezone(member_zone(db, u)).strftime("%a %d %b %H:%M %Z")
            notify(db, u, "club_session_reminder", f"{club.name} starts {local}", paper.title if paper else "",
                   {"club_id": club.id, "session_id": sess.id, "jitsi_url": meeting.link(sess.id), "when": label})
            sent += 1
        sess.reminders = [*(sess.reminders or []), label]
        # a 1h reminder implies the 24h one is moot
        if label == "1h" and "24h" not in sess.reminders:
            sess.reminders = [*sess.reminders, "24h"]
    return sent


def schedule_due_sessions(db: Session, now: datetime | None = None) -> dict[str, int]:
    """Job: close finished sessions, schedule the next session where due, send reminders. Idempotent."""
    now = _aware(now or datetime.now(UTC))
    out = {"scheduled": 0, "reminders": 0, "closed": 0}
    for club in db.execute(select(JournalClub).where(JournalClub.active.is_(True))).scalars().all():
        sessions = db.execute(select(ClubSession).where(ClubSession.club_id == club.id, ClubSession.status == "scheduled")
                              ).scalars().all()
        upcoming = False
        for s in sessions:
            if _aware(s.end_at) <= now:
                s.status = "done"
                paper = db.get(ClubPaper, s.paper_id) if s.paper_id else None
                if paper:
                    paper.status = "done"
                out["closed"] += 1
            else:
                upcoming = True
                out["reminders"] += _send_reminders(db, club, s, now)
        if upcoming:
            continue
        last = db.execute(select(ClubSession).where(ClubSession.club_id == club.id).order_by(ClubSession.start_at.desc()).limit(1)
                          ).scalar_one_or_none()
        base = add_interval(_aware(last.start_at), club.cadence) if last else _aware(club.start_after or now)
        if base - now <= SCHEDULE_LEAD and schedule_next(db, club, now):
            out["scheduled"] += 1
    return out
