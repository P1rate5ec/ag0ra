from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import groups as core
from agora.core.models import User

from ..models import Bot, BotInstall
from ..posting import aware, post_as_bot

log = logging.getLogger("agora.bots")


@dataclass
class Ctx:
    db: Session
    group_id: str
    user_id: str
    topic: str
    args: str
    install: BotInstall
    now: datetime

    def is_admin(self) -> bool:
        m = core.membership(self.db, self.group_id, self.user_id)
        return bool(m and m.role == "admin")


def set_state(inst: BotInstall, **kw: Any) -> None:
    inst.state = {**(inst.state or {}), **kw}  # reassign so the JSON column is flagged dirty


def name_of(db: Session, user_id: str) -> str:
    u = db.get(User, user_id)
    return u.display_name if u and u.display_name else "A member"


def clip(text: str, n: int = 200) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


class BuiltinBot:
    key = ""
    name = ""
    handle = ""
    description = ""
    commands: tuple[str, ...] = ()
    interval_seconds = 0  # 0 = no scheduled work

    def handle_command(self, command: str, ctx: Ctx) -> str | None:
        return None

    def tick_install(self, db: Session, inst: BotInstall, now: datetime) -> str | None:
        return None

    def installs(self, db: Session) -> list[tuple[BotInstall, Bot]]:
        rows = db.execute(select(BotInstall, Bot).join(Bot, Bot.id == BotInstall.bot_id)
                          .where(Bot.builtin_key == self.key, Bot.status == "active")).all()
        return [(i, b) for i, b in rows]

    def tick(self, db: Session, now: datetime) -> int:
        """Run scheduled work for every install that is due. Returns how many posts were made."""
        if not self.interval_seconds:
            return 0
        posted = 0
        for inst, bot in self.installs(db):
            interval = int(inst.config.get("interval_seconds", self.interval_seconds))
            last = aware(inst.last_tick_at)
            if last and (now - last).total_seconds() < interval:
                continue
            inst.last_tick_at = now
            try:
                text = self.tick_install(db, inst, now)
            except Exception:
                log.exception("bot tick failed for %s", self.key)
                continue
            if text and post_as_bot(db, bot, inst.group_id, inst.config.get("topic", "bots"), text):
                posted += 1
        return posted
