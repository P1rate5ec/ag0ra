"""Where training happens: a jointly controlled workspace or Neutral Ground. Interface only; no data passes through Agora."""
from __future__ import annotations

from typing import Any, Protocol

KINDS = ("workspace", "neutral_ground")


class TrainingLocation(Protocol):
    def start(self, coop_id: str, round_number: int, dataset_hashes: list[str], base_model: str) -> str:
        """Ask the location to start a round on datasets identified only by hash. Returns a job reference."""
        ...


class FakeTrainingLocation:
    def __init__(self) -> None:
        self.jobs: list[dict[str, Any]] = []

    def start(self, coop_id: str, round_number: int, dataset_hashes: list[str], base_model: str) -> str:
        ref = f"fake-job-{coop_id[:6]}-{round_number}"
        self.jobs.append({"ref": ref, "hashes": list(dataset_hashes), "base_model": base_model})
        return ref


_loc: TrainingLocation | None = None


def get_location(kind: str) -> TrainingLocation:
    return _loc or FakeTrainingLocation()


def set_location(loc: TrainingLocation | None) -> None:
    global _loc
    _loc = loc
