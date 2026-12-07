"""Outgoing email for replies to signed-out tickets. Only a recording fake exists: no real email provider is wired
yet (docs/NEEDS_HUMAN.md). Tests and dev never send anything."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Protocol

log = logging.getLogger("agora.support")


class Mailer(Protocol):
    def send(self, to: str, subject: str, body: str) -> None: ...


@dataclass
class FakeMailer:
    sent: list[tuple[str, str, str]] = field(default_factory=list)

    def send(self, to: str, subject: str, body: str) -> None:
        self.sent.append((to, subject, body))
        log.info("support email queued (fake mailer, not sent)")  # no address or body in logs


_mailer: Mailer | None = None


def get_mailer() -> Mailer:
    global _mailer
    if _mailer is None:
        _mailer = FakeMailer()
    return _mailer


def set_mailer(m: Mailer | None) -> None:
    global _mailer
    _mailer = m
