"""Sealed room where a tester probes the model. Interface + fake. A real room would be a Neutral Ground style
locked server (no download, egress only to the finding form), or the House Exam EndpointRunner behind a proxy."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from agora.core.ids import new_id


class SealedRoom(Protocol):
    def open(self, programme_id: str, tester_id: str, model_label: str) -> str: ...
    def close(self, ref: str) -> dict: ...


@dataclass
class FakeSealedRoom:
    rooms: dict[str, str] = field(default_factory=dict)

    def open(self, programme_id: str, tester_id: str, model_label: str) -> str:
        ref = new_id("room")
        self.rooms[ref] = "open"
        return ref

    def close(self, ref: str) -> dict:
        self.rooms[ref] = "closed"
        return {"ref": ref, "wiped": True, "attested": False}


_room: list[SealedRoom] = [FakeSealedRoom()]


def get_room() -> SealedRoom:
    return _room[0]


def set_room(r: SealedRoom | None) -> None:
    _room[0] = r or FakeSealedRoom()
