from __future__ import annotations

from .arxiv import ArxivWatcherBot
from .base import BuiltinBot
from .matcher import MatcherBot
from .paper import PaperOfTheDayBot
from .reading import ReadingGroupBot
from .skillswap import SkillSwapBot

BUILTINS: dict[str, BuiltinBot] = {b.key: b for b in (MatcherBot(), PaperOfTheDayBot(), ArxivWatcherBot(), ReadingGroupBot(), SkillSwapBot())}


def by_command(command: str) -> BuiltinBot | None:
    return next((b for b in BUILTINS.values() if command in b.commands), None)
