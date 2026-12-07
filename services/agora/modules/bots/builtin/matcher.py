from __future__ import annotations

from agora.core import groups as core

from .base import BuiltinBot, Ctx, clip, name_of


class MatcherBot(BuiltinBot):
    key, name, handle = "matcher", "Matcher", "matcher"
    description = "Suggests people who could join your group: /match [what you need]"
    commands = ("match",)

    def handle_command(self, command: str, ctx: Ctx) -> str | None:
        db = ctx.db
        try:
            from agora.modules.matching.api import search_people
        except ImportError:
            return "Matching is not available yet."
        group = core.get_group(db, ctx.group_id)
        query = ctx.args.strip() or f"{group.name}. {group.description}"
        members = set(core.member_ids(db, ctx.group_id))
        exclude = set(members)
        try:
            from agora.modules.moderation.api import blocked_ids

            for uid in members:
                exclude |= set(blocked_ids(db, uid))
        except ImportError:
            pass
        try:
            hits = search_people(db, query[:500], exclude_user_ids=tuple(exclude), limit=5)
        except Exception:  # noqa: BLE001
            return "Matching is unavailable right now."
        if not hits:
            return "No suggestions found. Try describing what you need, e.g. `/match Bayesian statistics`."
        lines = [f"- {name_of(db, h['user_id'])}: {clip(str(h.get('why', '')), 160)} (score {float(h.get('score', 0)):.2f})" for h in hits]
        return "Suggested people (an admin can invite them from the group page):\n" + "\n".join(lines)
