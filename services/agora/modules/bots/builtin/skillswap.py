"""Skill Swap and Teach-Back: members list skills offered and wanted, the bot pairs swaps and tracks teach-backs."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agora.core import groups as core
from agora.core import meetings

from ..models import BotInstall, SkillEntry, SkillSwap
from ..posting import aware
from .base import BuiltinBot, Ctx, clip, name_of

USAGE = ("Usage: /swap offer <skill> | want <skill> | list | remove <skill> | match | "
         "schedule <id> <YYYY-MM-DD HH:MM UTC> | done <id> | rep")


MEETING_KIND = "skillswap"


def _meeting_access(db: Session, swap_id: str, viewer_id: str) -> meetings.MeetingAccess | None:
    """Only the swap's teacher and learner, while both are still in the group."""
    s = db.get(SkillSwap, swap_id)
    if s is None or viewer_id not in (s.teacher_id, s.learner_id) or not core.is_member(db, s.group_id, viewer_id):
        return None
    return meetings.MeetingAccess(room=meetings.room_for_ref(MEETING_KIND, s.id), moderator=True)


meetings.register_resolver(MEETING_KIND, _meeting_access)


def reputation(db: Session, group_id: str | None, user_id: str) -> int:
    stmt = select(func.count()).select_from(SkillSwap).where(SkillSwap.teacher_id == user_id, SkillSwap.status == "done")
    if group_id:
        stmt = stmt.where(SkillSwap.group_id == group_id)
    return int(db.execute(stmt).scalar() or 0)


def _find_swap(db: Session, group_id: str, ref: str) -> SkillSwap | None:
    ref = ref.strip().lower()
    if len(ref) < 4:
        return None
    for s in db.execute(select(SkillSwap).where(SkillSwap.group_id == group_id)).scalars():
        if s.id.lower().endswith(ref):
            return s
    return None


def _short(s: SkillSwap) -> str:
    return s.id[-6:]


def pair_up(db: Session, group_id: str) -> list[SkillSwap]:
    rows = db.execute(select(SkillEntry).where(SkillEntry.group_id == group_id)).scalars().all()
    members = set(core.member_ids(db, group_id, humans_only=True))
    offers = [r for r in rows if r.kind == "offer" and r.user_id in members]
    wants = [r for r in rows if r.kind == "want" and r.user_id in members]
    existing = {(s.teacher_id, s.learner_id, s.skill) for s in
                db.execute(select(SkillSwap).where(SkillSwap.group_id == group_id)).scalars()}
    made: list[SkillSwap] = []
    # mutual swaps first (A teaches B and B teaches A), then one-way teach-backs
    offer_by = {(o.user_id, o.skill.lower()): o for o in offers}
    pairs = [(o, w) for o in offers for w in wants if o.skill.lower() == w.skill.lower() and o.user_id != w.user_id]
    pairs.sort(key=lambda p: not any(w2.user_id == p[0].user_id and (p[1].user_id, w2.skill.lower()) in offer_by for w2 in wants))
    busy: set[str] = set()
    for o, w in pairs:
        key = (o.user_id, w.user_id, o.skill.lower())
        if key in existing or o.user_id in busy or w.user_id in busy:
            continue
        s = SkillSwap(group_id=group_id, teacher_id=o.user_id, learner_id=w.user_id, skill=o.skill.lower())
        db.add(s)
        made.append(s)
        existing.add(key)
        busy |= {o.user_id, w.user_id}
    db.flush()
    return made


class SkillSwapBot(BuiltinBot):
    key, name, handle = "skill_swap", "Skill Swap", "skillswap"
    description = "Trade lessons: list skills you offer and want, get paired, run short teach-back sessions."
    commands = ("swap",)
    interval_seconds = 600

    def handle_command(self, command: str, ctx: Ctx) -> str | None:
        db, gid, uid = ctx.db, ctx.group_id, ctx.user_id
        parts = ctx.args.strip().split(None, 1)
        sub, arg = (parts[0].lower() if parts else ""), clip(parts[1], 100) if len(parts) > 1 else ""
        if sub in ("offer", "want") and arg:
            have = db.execute(select(SkillEntry).where(SkillEntry.group_id == gid, SkillEntry.user_id == uid,
                                                       SkillEntry.kind == sub, func.lower(SkillEntry.skill) == arg.lower())).first()
            if not have:
                db.add(SkillEntry(group_id=gid, user_id=uid, kind=sub, skill=arg))
            return f"Noted: you {'offer' if sub == 'offer' else 'want to learn'} {arg}."
        if sub == "remove" and arg:
            for r in db.execute(select(SkillEntry).where(SkillEntry.group_id == gid, SkillEntry.user_id == uid,
                                                         func.lower(SkillEntry.skill) == arg.lower())).scalars():
                db.delete(r)
            return "Removed."
        if sub == "list":
            rows = db.execute(select(SkillEntry).where(SkillEntry.group_id == gid)).scalars().all()
            if not rows:
                return "No skills listed yet. Try `/swap offer Python` or `/swap want statistics`."
            return "\n".join(f"- {name_of(db, r.user_id)} {'offers' if r.kind == 'offer' else 'wants'}: {r.skill}" for r in rows[:40])
        if sub == "match":
            made = pair_up(db, gid)
            if not made:
                return "No new pairs. Add more skills with `/swap offer ...` and `/swap want ...`."
            return "Proposed teach-backs (30 minutes each):\n" + "\n".join(
                f"- {_short(s)}: {name_of(db, s.teacher_id)} teaches {s.skill} to {name_of(db, s.learner_id)}. "
                f"Pick a time with `/swap schedule {_short(s)} 2026-12-12 17:00`" for s in made)
        if sub == "schedule":
            ref, _, when = arg.partition(" ")
            s = _find_swap(db, gid, ref)
            if not s or uid not in (s.teacher_id, s.learner_id):
                return "Swap not found."
            try:
                t = datetime.strptime(when.replace("UTC", "").strip(), "%Y-%m-%d %H:%M").replace(tzinfo=UTC)
            except ValueError:
                return "Give the time as YYYY-MM-DD HH:MM in UTC."
            if t < ctx.now:
                return "That time is in the past."
            s.status, s.scheduled_at, s.reminded = "scheduled", t, False
            link = meetings.agora_link(MEETING_KIND, s.id)  # no token in chat: signed per viewer when opened
            return f"Scheduled {s.skill}: {name_of(db, s.teacher_id)} teaches {name_of(db, s.learner_id)} on {t:%a %d %b %H:%M} UTC. {link}"
        if sub == "done":
            s = _find_swap(db, gid, arg)
            if not s or s.learner_id != uid or s.status == "done":
                return "Only the learner can mark a session done."
            s.status = "done"
            return f"Teach-back done. {name_of(db, s.teacher_id)} now has {reputation(db, gid, s.teacher_id)} completed teach-backs."
        if sub == "rep":
            return f"{name_of(db, uid)}: {reputation(db, gid, uid)} completed teach-backs in this group."
        return USAGE

    def tick_install(self, db: Session, inst: BotInstall, now: datetime) -> str | None:
        due = [s for s in db.execute(select(SkillSwap).where(SkillSwap.group_id == inst.group_id, SkillSwap.status == "scheduled",
                                                             SkillSwap.reminded.is_(False))).scalars()
               if s.scheduled_at and timedelta(0) <= aware(s.scheduled_at) - now <= timedelta(hours=1)]
        for s in due:
            s.reminded = True
        if not due:
            return None
        return "Teach-back reminder:\n" + "\n".join(
            f"- {s.skill}: {name_of(db, s.teacher_id)} and {name_of(db, s.learner_id)} at {aware(s.scheduled_at):%H:%M} UTC" for s in due)
