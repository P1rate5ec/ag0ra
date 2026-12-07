"""Reading-group scheduler: propose slots that are sociable in every member's timezone, poll, confirm, remind."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from agora.core import groups as core
from agora.core import meetings

from ..models import BotInstall
from .base import BuiltinBot, Ctx, clip, set_state

USAGE = "Usage: /readinggroup propose <paper or topic> | vote <n> | status | confirm | cancel"


MEETING_KIND = "readinggroup"


def _meeting_access(db: Session, install_id: str, viewer_id: str) -> meetings.MeetingAccess | None:
    """Members of the install's group, once a session is confirmed; the proposer and group admins moderate."""
    inst = db.get(BotInstall, install_id)
    poll = (inst.state or {}).get("poll") or {} if inst is not None else {}
    if inst is None or not inst.group_id or poll.get("status") != "confirmed":
        return None
    m = core.membership(db, inst.group_id, viewer_id)
    if m is None:
        return None
    moderator = m.role == "admin" or poll.get("proposer") == viewer_id
    return meetings.MeetingAccess(room=meetings.room_for_ref(MEETING_KIND, inst.id), moderator=moderator)


meetings.register_resolver(MEETING_KIND, _meeting_access)


def member_zones(db: Session, group_id: str) -> dict[str, ZoneInfo | None]:
    try:
        from agora.modules.profile.api import get_profile
    except ImportError:
        get_profile = None  # type: ignore[assignment]
    zones: dict[str, ZoneInfo | None] = {}
    for uid in core.member_ids(db, group_id, humans_only=True):
        tz = (get_profile(db, uid) or {}).get("timezone") if get_profile else None
        try:
            zones[uid] = ZoneInfo(tz) if tz else None
        except Exception:  # noqa: BLE001
            zones[uid] = None
    return zones


def propose_slots(zones: dict[str, ZoneInfo | None], now: datetime, n: int = 3) -> list[datetime]:
    """Best UTC hours over the next 7 days: most members between 08:00 and 21:00 local, then closest to 'evening'."""
    start = (now + timedelta(days=1)).replace(minute=0, second=0, microsecond=0)
    scored = []
    for day in range(7):
        for hour in range(24):
            t = start.replace(hour=hour) + timedelta(days=day)
            ok = 0
            for z in zones.values():
                local = t.astimezone(z) if z else t
                ok += 8 <= local.hour < 21
            mid = sum(abs((t.astimezone(z) if z else t).hour - 18) for z in zones.values())
            scored.append((-ok, mid, t))
    scored.sort()
    picked: list[datetime] = []
    for _, _, t in scored:
        if all(t.date() != p.date() for p in picked):
            picked.append(t)
        if len(picked) == n:
            break
    return sorted(picked)


def _fmt(t: datetime) -> str:
    return t.strftime("%a %d %b %H:%M UTC")


def _poll_text(poll: dict) -> str:
    votes = poll["votes"]
    lines = [f"Reading group: {poll['topic']}"]
    for i, iso in enumerate(poll["options"], 1):
        lines.append(f"{i}. {_fmt(datetime.fromisoformat(iso))} ({sum(1 for v in votes.values() if v == i - 1)} votes)")
    lines.append("Vote with `/readinggroup vote <n>`; an admin or the proposer confirms with `/readinggroup confirm`.")
    return "\n".join(lines)


class ReadingGroupBot(BuiltinBot):
    key, name, handle = "reading_group", "Reading group scheduler", "readinggroup"
    description = "Finds meeting times across timezones, runs a poll, confirms and reminds."
    commands = ("readinggroup", "rg")
    interval_seconds = 300

    def handle_command(self, command: str, ctx: Ctx) -> str | None:
        parts = ctx.args.strip().split(None, 1)
        sub, arg = (parts[0].lower() if parts else "status"), (parts[1] if len(parts) > 1 else "")
        inst, poll = ctx.install, ctx.install.state.get("poll")
        if sub == "propose":
            if not arg.strip():
                return USAGE
            if poll and poll.get("status") == "open":
                return "A poll is already open. Confirm or cancel it first."
            slots = propose_slots(member_zones(ctx.db, ctx.group_id), ctx.now)
            poll = {"topic": clip(arg, 150), "options": [t.isoformat() for t in slots], "votes": {},
                    "status": "open", "proposer": ctx.user_id}
            set_state(inst, poll=poll)
            return _poll_text(poll)
        if not poll or poll.get("status") not in ("open", "confirmed"):
            return "No reading group poll yet. " + USAGE
        if sub == "status":
            return _poll_text(poll) if poll["status"] == "open" else f"Confirmed: {_fmt(datetime.fromisoformat(poll['when']))}. {poll['link']}"
        if poll["status"] != "open":
            return "Already confirmed."
        if sub == "vote":
            try:
                idx = int(arg.strip()) - 1
                assert 0 <= idx < len(poll["options"])
            except (ValueError, AssertionError):
                return f"Vote with a number from 1 to {len(poll['options'])}."
            poll = {**poll, "votes": {**poll["votes"], ctx.user_id: idx}}
            set_state(inst, poll=poll)
            return _poll_text(poll)
        if sub in ("confirm", "cancel"):
            if not (ctx.is_admin() or ctx.user_id == poll["proposer"]):
                return "Only the proposer or a group admin can do that."
            if sub == "cancel":
                set_state(inst, poll={**poll, "status": "cancelled"})
                return "Poll cancelled."
            tally = [sum(1 for v in poll["votes"].values() if v == i) for i in range(len(poll["options"]))]
            when = poll["options"][max(range(len(tally)), key=lambda i: (tally[i], -i))]
            link = meetings.agora_link(MEETING_KIND, inst.id)  # no token in chat: signed per viewer when opened
            set_state(inst, poll={**poll, "status": "confirmed", "when": when, "link": link, "reminded": False})
            return f"Confirmed: {poll['topic']} on {_fmt(datetime.fromisoformat(when))}. Video: {link}"
        return USAGE

    def tick_install(self, db: Session, inst: BotInstall, now: datetime) -> str | None:
        poll = inst.state.get("poll") or {}
        if poll.get("status") != "confirmed" or poll.get("reminded"):
            return None
        when = datetime.fromisoformat(poll["when"]).replace(tzinfo=UTC) if "+" not in poll["when"] else datetime.fromisoformat(poll["when"])
        if timedelta(0) <= when - now <= timedelta(hours=1):
            set_state(inst, poll={**poll, "reminded": True})
            return f"Reminder: reading group \"{poll['topic']}\" starts at {_fmt(when)}. {poll['link']}"
        return None
