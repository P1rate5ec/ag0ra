"""Locked names (code constants) and proposed mechanics (data/rules.json, tunable without a migration)."""
from __future__ import annotations

import itertools
import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

# LOCKED by the founder on 2026-12-06. Do not rename.
TIERS: tuple[str, ...] = ("Scholar", "Encyclopedist", "Psychohistorian", "First Speaker", "Bombadil")
LEVELS: tuple[str, ...] = ("Rama", "Delta-V", "Baxter", "Axiom", "Parallax")
POINTS = "Radiants"
RADIANTS_PER_PARSEC = 1000
AWARD_NAMES: dict[str, str] = {
    "prime_radiant": "The Prime Radiant",
    "vault": "The Vault",
    "seldon_crisis": "Seldon Crisis",
    "whisper_ship": "The Whisper-Ship",
    "peer": "Peer award",
}
MASCOT = "Finn"
VISIBILITY_LEVELS = ("public", "connections", "private")
DEFAULT_VISIBILITY = "private"  # spec section 2.6: private by default

_DEFAULT_FILE = Path(__file__).parent / "data" / "rules.json"


@lru_cache
def rules() -> dict[str, Any]:
    """The proposal rules (thresholds, earn rules, caps, award rules, unlocks). Cached; restart to reload."""
    path = Path(os.environ.get("AGORA_REPUTATION_RULES_FILE") or _DEFAULT_FILE)
    data = json.loads(path.read_text())
    t = data["thresholds"]
    if len(t) != len(TIERS) * len(LEVELS) or t[0] != 0 or any(b <= a for a, b in itertools.pairwise(t)):
        raise ValueError("reputation thresholds must be 25 strictly increasing numbers starting at 0")
    return data


def thresholds() -> list[int]:
    return list(rules()["thresholds"])


def step_for(radiants: int) -> int:
    """1-based step (1 = Scholar · Rama, 25 = Bombadil · Parallax) for a Radiant total."""
    step = 1
    for i, t in enumerate(thresholds(), start=1):
        if radiants >= t:
            step = i
    return step


def name_of(step: int) -> tuple[str, str]:
    i = step - 1
    return TIERS[i // len(LEVELS)], LEVELS[i % len(LEVELS)]


def earn_rules(event: str | None = None) -> list[dict[str, Any]]:
    return [r for r in rules()["earn"] if event is None or r["event"] == event]


def reverse_rules(event: str | None = None) -> list[dict[str, Any]]:
    return [r for r in rules().get("reverse", []) if event is None or r["event"] == event]


def subscribed_events() -> list[str]:
    seen: list[str] = []
    for r in earn_rules() + reverse_rules():
        if r["event"] not in seen:
            seen.append(r["event"])
    return seen


def award_rule(kind: str) -> dict[str, Any] | None:
    return rules()["awards"].get(kind)


def caps() -> dict[str, int]:
    return dict(rules()["caps"])


def unlocks_for_tier(tier: str) -> list[str]:
    """Everything unlocked at `tier` and the tiers below it."""
    out: list[str] = []
    table = rules().get("unlocks", {})
    for t in TIERS[: TIERS.index(tier) + 1]:
        out += table.get(t, [])
    return out


def ladder() -> dict[str, Any]:
    t = thresholds()
    return {
        "points": POINTS, "radiants_per_parsec": RADIANTS_PER_PARSEC, "mascot": MASCOT,
        "tiers": list(TIERS), "levels": list(LEVELS),
        "steps": [{"step": i + 1, "tier": name_of(i + 1)[0], "level": name_of(i + 1)[1], "radiants": t[i]}
                  for i in range(len(t))],
        "awards": [{"kind": k, "name": v, "radiants": (award_rule(k) or {}).get("radiants", 0)}
                   for k, v in AWARD_NAMES.items()],
        "earn": [{"event": r["event"], "amount": r["amount"]} for r in earn_rules()],
        "caps": caps(), "unlocks": rules().get("unlocks", {}),
        "proposal": True,
        "note": "Names are final. Thresholds, earn rules, caps and unlocks are proposals and may change.",
    }
