from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from agora.core import groups as core

from ..models import BotInstall
from .base import BuiltinBot, Ctx, set_state
from .papers import fetch_papers, render


def group_topics(db: Session, inst: BotInstall) -> list[str]:
    cfg = inst.config.get("topics")
    if cfg:
        return [str(t) for t in cfg][:8]
    try:
        from agora.modules.profile.api import get_profile
    except ImportError:
        return []
    counts: Counter[str] = Counter()
    for uid in core.member_ids(db, inst.group_id, humans_only=True):
        prof = get_profile(db, uid) or {}
        counts.update(str(t).lower() for t in (prof.get("topics") or []) if isinstance(t, str))
    return [t for t, _ in counts.most_common(5)]


class PaperOfTheDayBot(BuiltinBot):
    key, name, handle = "paper_of_the_day", "Paper of the day", "paperoftheday"
    description = "Posts one paper a day that fits the group's topics. /paper posts one now."
    commands = ("paper",)
    interval_seconds = 86400

    def _pick(self, db: Session, inst: BotInstall, now: datetime) -> str | None:
        topics = group_topics(db, inst)
        if not topics:
            return None
        seen = list(inst.state.get("seen", []))
        for p in fetch_papers(db, topics, [], now - timedelta(days=30)):
            if p["id"] not in seen:
                set_state(inst, seen=(seen + [p["id"]])[-200:])
                return "Paper of the day\n" + render(p)
        return None

    def handle_command(self, command: str, ctx: Ctx) -> str | None:
        return self._pick(ctx.db, ctx.install, ctx.now) or "No new paper found for this group's topics. Set topics with the install config."

    def tick_install(self, db: Session, inst: BotInstall, now: datetime) -> str | None:
        return self._pick(db, inst, now)
