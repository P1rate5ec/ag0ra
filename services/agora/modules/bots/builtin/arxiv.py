from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from ..models import BotInstall
from ..posting import aware
from .base import BuiltinBot, Ctx, set_state
from .papers import fetch_papers, render

MAX_SUBS = 10


class ArxivWatcherBot(BuiltinBot):
    key, name, handle = "arxiv_watcher", "arXiv watcher", "arxivwatcher"
    description = "Posts new arXiv papers for the group's keywords and categories: /arxiv add|remove|list <keyword or cat:cs.LG>"
    commands = ("arxiv",)
    interval_seconds = 6 * 3600

    def handle_command(self, command: str, ctx: Ctx) -> str | None:
        parts = ctx.args.strip().split(None, 1)
        sub = parts[0].lower() if parts else "list"
        arg = parts[1].strip()[:60] if len(parts) > 1 else ""
        subs: list[str] = list(ctx.install.state.get("subs", []))
        if sub == "add" and arg:
            if arg.lower() not in (s.lower() for s in subs):
                if len(subs) >= MAX_SUBS:
                    return f"At most {MAX_SUBS} subscriptions per group."
                subs.append(arg)
                set_state(ctx.install, subs=subs)
            return f"Watching: {', '.join(subs)}"
        if sub == "remove" and arg:
            set_state(ctx.install, subs=[s for s in subs if s.lower() != arg.lower()])
            return "Removed."
        if sub == "list":
            return "Watching: " + (", ".join(subs) if subs else "nothing yet. Use `/arxiv add <keyword or cat:cs.LG>`")
        return "Usage: /arxiv add <keyword or cat:cs.LG> | remove <x> | list"

    def tick_install(self, db: Session, inst: BotInstall, now: datetime) -> str | None:
        subs = list(inst.state.get("subs", []))
        if not subs:
            return None
        cats = [s[4:] for s in subs if s.lower().startswith("cat:")]
        kws = [s for s in subs if not s.lower().startswith("cat:")]
        raw_since = inst.state.get("since")
        since = aware(datetime.fromisoformat(raw_since)) if raw_since else now - timedelta(days=1)
        set_state(inst, since=now.isoformat())
        seen = list(inst.state.get("seen", []))
        fresh = [p for p in fetch_papers(db, kws, cats, since - timedelta(hours=1)) if p["id"] not in seen][:5]
        if not fresh:
            return None
        set_state(inst, seen=(seen + [p["id"] for p in fresh])[-300:])
        return "New on arXiv for this group:\n" + "\n".join(f"- {render(p)}" for p in fresh)
