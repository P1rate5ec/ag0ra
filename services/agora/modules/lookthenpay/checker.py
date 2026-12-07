"""Interfaces: the sealed room (`Ground`) and the `Checker` that answers the Deal Card's questions.

The checker returns pass/fail per assertion ONLY: no values, rows or samples leave the room. Checks are simple
and countable on purpose (an AI referee can be fooled). Fakes are the defaults; nothing real runs here.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from agora.core.ids import new_id

ASSERTION_KINDS = ("row_count_at_least", "columns_include", "sha256_equals", "metric_at_least", "format_is")


class Ground(Protocol):
    def open(self, listing_id: str, seller_id: str, buyer_id: str) -> str: ...
    def load(self, session_id: str, artifact_sha256: str, facts: dict[str, Any]) -> None: ...
    def facts(self, session_id: str) -> dict[str, Any]: ...
    def wipe(self, session_id: str) -> dict: ...


class Checker(Protocol):
    def evaluate(self, assertions: list[dict], facts: dict[str, Any]) -> dict[str, bool]: ...


@dataclass
class FakeGround:
    """In-memory sealed room. `facts` stand in for what a fixed script would measure on the sealed copy.
    The real one is `neutralground.api` (open_session / submit_manifest / wipe) on confidential compute."""

    sessions: dict[str, dict] = field(default_factory=dict)
    measured: dict[str, dict] = field(default_factory=dict)  # tests: sha256 -> what the script would measure
    fail_wipe: bool = False

    def open(self, listing_id, seller_id, buyer_id):
        sid = new_id("ground")
        self.sessions[sid] = {"listing_id": listing_id, "facts": {}, "wiped": False}
        return sid

    def load(self, session_id, artifact_sha256, facts):
        measured = {**self.measured.get(artifact_sha256, {}), **facts}
        self.sessions[session_id].update(sha256=artifact_sha256, facts=measured)

    def facts(self, session_id):
        s = self.sessions[session_id]
        return {} if s["wiped"] else {**s["facts"], "sha256": s.get("sha256")}

    def wipe(self, session_id):
        if self.fail_wipe:
            raise RuntimeError("wipe failed")
        self.sessions[session_id].update(facts={}, wiped=True)
        return {"session_id": session_id, "wiped": True}


class FakeChecker:
    """A fixed script: each assertion kind is a plain comparison."""

    def evaluate(self, assertions, facts):
        out: dict[str, bool] = {}
        for a in assertions:
            kind, p = a["kind"], a.get("params", {})
            try:
                if kind == "row_count_at_least":
                    ok = int(facts.get("rows", -1)) >= int(p["min"])
                elif kind == "columns_include":
                    ok = set(p["columns"]) <= set(facts.get("columns", []))
                elif kind == "sha256_equals":
                    ok = facts.get("sha256") == p["sha256"]
                elif kind == "metric_at_least":
                    ok = float(facts.get("metrics", {}).get(p["metric"], float("-inf"))) >= float(p["min"])
                elif kind == "format_is":
                    ok = facts.get("format") == p["format"]
                else:
                    ok = False
            except (KeyError, TypeError, ValueError):
                ok = False
            out[str(a["id"])] = bool(ok)
        return out


def _default_ground() -> Ground:
    """AGORA_LTP_GROUND = fake | sealed | auto (default: sealed when AGORA_NEUTRALGROUND_PROVIDER=container)."""
    import os

    choice = os.environ.get("AGORA_LTP_GROUND", "auto").strip().lower()
    if choice == "sealed" or (choice == "auto" and os.environ.get("AGORA_NEUTRALGROUND_PROVIDER") == "container"):
        from .sealed import SealedGround

        return SealedGround()
    return FakeGround()


_ground: Ground | None = None
_checker: Checker = FakeChecker()


def get_ground() -> Ground:
    global _ground
    if _ground is None:
        _ground = _default_ground()
    return _ground


def get_checker() -> Checker:
    return _checker


def set_backends(ground: Ground | None = None, checker: Checker | None = None) -> None:
    global _ground, _checker
    _ground = ground or FakeGround()
    _checker = checker or FakeChecker()
