"""Realistic small fixtures and a fake world for the other modules matching depends on."""
from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from agora.modules.matching import deps

PHYSICIST = {
    "fields": ["Physics"],
    "methods": ["light-sheet microscopy", "single-particle tracking"],
    "topics": ["soft matter", "polymer dynamics"],
    "bio": "Biophysicist imaging polymer dynamics in living cells with light-sheet microscopy and "
           "single-particle tracking; diffusion analysis of fluorescent probes.",
    "goals": ["collaborator"],
    "languages": ["en"],
}
BIOLOGIST = {
    "fields": ["Biology"],
    "methods": ["light-sheet microscopy", "single-particle tracking"],
    "topics": ["zebrafish development"],
    "bio": "Developmental biologist using light-sheet microscopy and single-particle tracking of "
           "fluorescent probes to follow diffusion in zebrafish embryos.",
    "goals": ["collaborator"],
    "languages": ["en", "de"],
}
STRING_THEORIST = {
    "fields": ["Physics"],
    "methods": ["conformal bootstrap"],
    "topics": ["quantum gravity"],
    "bio": "Theoretical physicist working on holography, string theory and quantum gravity; "
           "conformal field theory in living dimensions.",
    "goals": ["collaborator"],
    "languages": ["en"],
}
ECONOMIST = {
    "fields": ["Economics"],
    "methods": ["difference-in-differences"],
    "topics": ["labour markets"],
    "bio": "Labour economist estimating minimum wage effects with difference-in-differences panels.",
    "goals": ["collaborator"],
    "languages": ["en"],
}


@dataclass
class FakeWorld:
    profiles: dict[str, dict] = field(default_factory=dict)
    works: dict[str, list[dict]] = field(default_factory=dict)
    blocks: set[tuple[str, str]] = field(default_factory=set)
    connections: set[tuple[str, str]] = field(default_factory=set)
    pending: set[tuple[str, str]] = field(default_factory=set)
    visible: dict[str, dict] = field(default_factory=dict)

    def block(self, a: str, b: str) -> None:
        self.blocks.add((a, b))

    def connect(self, a: str, b: str) -> None:
        self.connections.add((a, b))


def _text(p: dict) -> str:
    return " ".join([p.get("bio", ""), *p.get("methods", []), *p.get("topics", []), *p.get("fields", [])])


@pytest.fixture
def world(monkeypatch) -> FakeWorld:
    w = FakeWorld()
    monkeypatch.setattr(deps, "get_profile", lambda db, uid: w.profiles.get(uid))
    monkeypatch.setattr(deps, "profile_text", lambda db, uid: _text(w.profiles[uid]) if uid in w.profiles else "")
    # Unset visibility = everything the fixture profile has is visible (the explicit `None` still means "unknown").
    monkeypatch.setattr(deps, "visible_profile", lambda db, uid, viewer: w.visible.get(uid, w.profiles.get(uid)))
    monkeypatch.setattr(deps, "matchable_profile", lambda db, uid: w.profiles.get(uid))
    monkeypatch.setattr(deps, "hidden_from_matching", lambda db, uid: False)
    monkeypatch.setattr(deps, "public_profile_text",
                        lambda db, uid: _text(w.visible.get(uid, w.profiles.get(uid)) or {}) if uid in w.profiles else "")
    monkeypatch.setattr(deps, "works_for", lambda db, uid: w.works.get(uid, []))
    monkeypatch.setattr(deps, "blocked_ids", lambda db, uid: {b for a, b in w.blocks if a == uid})
    monkeypatch.setattr(deps, "is_blocked", lambda db, a, b: (a, b) in w.blocks or (b, a) in w.blocks)
    monkeypatch.setattr(
        deps, "connected_or_pending",
        lambda db, uid: {b for a, b in w.connections if a == uid} | {a for a, b in w.connections if b == uid},
    )
    monkeypatch.setattr(deps, "has_pending", lambda db, a, b: (a, b) in w.pending or (b, a) in w.pending)
    monkeypatch.setattr(deps, "are_connected", lambda db, a, b: (a, b) in w.connections or (b, a) in w.connections)
    return w
