"""Rule check for things that cannot legally or safely be traded. Hits go to moderator review, never into the graph.

This is a conservative keyword screen, not legal advice and not a compliance system. See README.
"""
from __future__ import annotations

import re

_RULES: dict[str, str] = {
    "human_samples": r"\b(human|patient|donor|clinical)\b.{0,40}\b(sample|samples|tissue|blood|serum|plasma|dna|cells?|biopsy|specimen)s?\b",
    "controlled_substances": r"\b(controlled substance|opioid|fentanyl|ketamine|cocaine|amphetamine|psilocybin|cannabis|lsd)\b",
    "select_agents": r"\b(select agent|anthrax|ebola|smallpox|botulinum|ricin|pathogen(?:ic)?|live virus|toxin)\b",
    "radioactive": r"\b(radioactive|radioisotope|fissile|enriched uranium|isotope source)\b",
    "export_controlled": r"\b(export[- ]controlled|itar|ear99|dual[- ]use|missile|munition|weapon|explosive|nerve agent)\b",
    "money": r"\b(pay(?:ment)?|cash|bitcoin|crypto|per hour rate|invoice|\$\s?\d+)\b",
    "animal_or_endangered": r"\b(live animals?|cites|endangered)\b",
}
_COMPILED = {k: re.compile(v, re.IGNORECASE | re.DOTALL) for k, v in _RULES.items()}


def check_item(title: str, description: str, tags: list[str], category: str) -> list[str]:
    text = " ".join([title, description, " ".join(tags)])
    reasons = [k for k, rx in _COMPILED.items() if rx.search(text)]
    if category not in CATEGORIES:
        reasons.append("unknown_category")
    return reasons


CATEGORIES = {"skill", "instrument_time", "reagent", "code_review", "proofreading", "compute", "other"}
