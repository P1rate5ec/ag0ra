"""Every number the For you ranker uses, in one place, plus the plain-language description members can read.

The shape follows X's published For You system (xai-org/x-algorithm, Apache-2.0): score = sum(weight x signal), then
multipliers (author diversity, out-of-network). X's signals are probabilities predicted by a trained model; Agora's
are small readable functions of the member's own data (see docs/feed/for-you-design.md). These defaults are reasoned,
not measured: tune them only with real members.
"""
from __future__ import annotations

import os
from dataclasses import asdict, dataclass
from typing import Any

MODE_ENV = "AGORA_FEED_FOR_YOU"


def mode() -> str:
    """`personal` = this pipeline; anything else = the launch ranker (`ranking.py`). Read on every call."""
    return "personal" if os.environ.get(MODE_ENV, "classic").strip().lower() == "personal" else "classic"


@dataclass(frozen=True)
class Params:
    # ---- weights of the signals (each signal is 0..1)
    w_topic: float = 3.0
    w_answers: float = 2.0  # close to one of the member's own open questions
    w_asks: float = 1.0  # a question in the member's area
    w_match: float = 1.2  # the author is a strong research match for the member
    w_taste: float = 2.0
    w_follow: float = 1.2
    w_tie: float = 1.0
    w_field: float = 0.6
    w_fresh: float = 1.5
    w_discussion: float = 0.8
    # ---- signal shapes
    fresh_half_life_hours: float = 24.0
    discussion_scale: float = 30.0  # weighted engagement at which "discussion" reaches 1
    tie_connection: float = 1.0
    tie_group: float = 0.6
    taste_top: int = 3  # taste = mean of the closest N posts the member liked / asked more of
    sim_floor: float = 0.05  # cosine below this counts as "not similar" (noise)
    # ---- multipliers
    out_of_network: float = 0.75
    seen: float = 0.3
    author_decay: float = 0.5  # X's author diversity: (1 - floor) * decay**k + floor for an author's k-th extra post
    author_floor: float = 0.25
    redundancy_start: float = 0.6  # cosine to an already chosen post above which a post is "the same topic again"
    redundancy_strength: float = 0.5
    less_threshold: float = 0.45  # cosine to a "show less" post above which the penalty applies
    less_strength: float = 0.8
    less_author_decay: float = 0.6  # per "show less" on the same author
    less_author_floor: float = 0.2
    # ---- candidates
    following_pages: int = 3
    recent_pages: int = 3
    page_size: int = 40
    similar_k: int = 60
    circle_k: int = 60
    max_age_days_in_network: int = 14
    max_age_days_out_of_network: int = 7
    match_authors: int = 80  # authors per request whose research match with the member is looked up
    max_open_questions: int = 5
    embed_budget: int = 40  # posts embedded on the fly per request (the index covers the rest)
    hydrate_factor: int = 3  # top limit*factor candidates are re-read with the member's token before selection
    # ---- feedback rows
    signal_cap: int = 300
    signal_max_age_days: int = 180
    signal_window: int = 100  # newest rows per kind used in one request

    def weights(self) -> dict[str, float]:
        return {"answers": self.w_answers, "asks": self.w_asks, "match": self.w_match,
                "topic": self.w_topic, "taste": self.w_taste, "follow": self.w_follow, "tie": self.w_tie,
                "field": self.w_field, "fresh": self.w_fresh, "discussion": self.w_discussion}


DEFAULT = Params()

SIGNALS: tuple[tuple[str, str, str], ...] = (
    ("answers", "Speaks to your open questions",
     "How close the post is to one of the open questions on your own profile."),
    ("asks", "A question you could answer",
     "The post asks a question and is close to your research profile."),
    ("match", "Research match",
     "How well you and the author match as researchers (as in People suggestions). Hidden profiles are left out."),
    ("topic", "Close to your research profile",
     "How close the post's text is to your own research profile. Only public posts are compared."),
    ("taste", "Like posts you asked for",
     "How close the post is to posts you asked to see more of and, only if you switch it on, posts you liked or saved."),
    ("follow", "You follow the author", "The post is by someone you follow."),
    ("tie", "Connection or group-mate", "You are connected with the author, or you share a group."),
    ("field", "Shared field", "The author lists a field you also list, where they let you see it."),
    ("fresh", "Recent", "Newer posts score higher. The score halves every 24 hours."),
    ("discussion", "Active discussion", "Replies, reposts and likes, counted gently so popular posts cannot take over."),
)

ADJUSTMENTS: tuple[tuple[str, str], ...] = (
    ("out_of_network", "Posts by people you do not follow rank a little lower."),
    ("author_repeat", "Each further post by the same author ranks lower, so one person cannot fill your feed."),
    ("redundancy", "A post on the same topic as one already picked ranks lower."),
    ("seen", "Posts already shown in this tab rank lower. This is remembered in your browser tab only."),
    ("less", "Posts close to ones you marked 'Show less like this' rank lower."),
)

NEVER_USED: tuple[str, ...] = (
    "what you look at or how long (no view, click or dwell tracking)",
    "direct messages, group chats and followers-only post text",
    "other people's private profile fields, likes or saves",
    "anything from outside Agora",
)


def describe(p: Params = DEFAULT) -> dict[str, Any]:
    """What "How For you works" shows. Plain data: the web app words it."""
    w = p.weights()
    return {
        "mode": mode(),
        "signals": [{"code": c, "name": n, "description": d, "weight": w[c]} for c, n, d in SIGNALS],
        "adjustments": [{"code": c, "description": d} for c, d in ADJUSTMENTS],
        "never_used": list(NEVER_USED),
        "sources": ["following", "similar", "circle", "recent"],
        "params": asdict(p),
    }
