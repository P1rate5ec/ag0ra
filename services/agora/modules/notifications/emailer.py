"""Outgoing e-mail behind a small client: SMTP (STARTTLS) when AGORA_SMTP_HOST is set, else a fake that records.

Env: AGORA_SMTP_HOST, AGORA_SMTP_PORT (default 587), AGORA_SMTP_USER, AGORA_SMTP_PASSWORD, AGORA_SMTP_FROM
(default "Agora <no-reply@localhost>"). Messages are plain text. Nothing here touches the network in tests or dev.
"""
from __future__ import annotations

import os
import smtplib
import ssl
from dataclasses import dataclass, field
from email.message import EmailMessage as _Mime
from email.utils import formatdate, make_msgid


@dataclass
class Email:
    to: str
    subject: str
    text: str
    headers: dict[str, str] = field(default_factory=dict)  # e.g. List-Unsubscribe
    # Idempotency key (the outbox row id): becomes a stable Message-ID, so a resend after a crash is the same
    # message to receiving servers and mail clients (which de-duplicate by Message-ID) rather than a second one.
    idempotency_key: str = ""


class EmailSender:
    name = "base"

    def send(self, email: Email) -> None:  # pragma: no cover - interface
        raise NotImplementedError


class FakeEmailSender(EmailSender):
    """Default when SMTP is not configured: keeps messages in memory (tests read `sent`)."""

    name = "fake"

    def __init__(self) -> None:
        self.sent: list[Email] = []
        self.fail_with: Exception | None = None  # tests: make the next sends raise

    def send(self, email: Email) -> None:
        if self.fail_with is not None:
            raise self.fail_with
        self.sent.append(email)


class SmtpEmailSender(EmailSender):
    """SMTP submission with STARTTLS (port 587). Login only when a user is set. A fresh connection per message
    keeps it simple; the volume is small (security notices and one digest per member per day)."""

    name = "smtp"

    def __init__(self, host: str, port: int = 587, user: str = "", password: str = "",
                 sender: str = "Agora <no-reply@localhost>", timeout: float = 15.0,
                 smtp_factory=smtplib.SMTP) -> None:
        self.host, self.port, self.user, self.password = host, port, user, password
        self.sender, self.timeout, self.smtp_factory = sender, timeout, smtp_factory

    def build(self, email: Email) -> _Mime:
        msg = _Mime()
        msg["From"] = self.sender
        msg["To"] = email.to
        msg["Subject"] = email.subject
        msg["Date"] = formatdate(localtime=False)
        domain = self.sender.rsplit("@", 1)[-1].strip(">") or "localhost"
        key = "".join(c for c in email.idempotency_key if c.isalnum() or c in "-.")[:64]
        msg["Message-ID"] = f"<{key}.notifications@{domain}>" if key else make_msgid(domain=domain)
        for k, v in email.headers.items():
            msg[k] = v
        msg.set_content(email.text)
        return msg

    def send(self, email: Email) -> None:
        with self.smtp_factory(self.host, self.port, timeout=self.timeout) as s:
            s.ehlo()
            s.starttls(context=ssl.create_default_context())
            s.ehlo()
            if self.user:
                s.login(self.user, self.password)
            s.send_message(self.build(email))


_sender: EmailSender | None = None


def set_email_sender(sender: EmailSender | None) -> None:
    """Override (tests). None resets to the env-based default."""
    global _sender
    _sender = sender


def _from_env() -> EmailSender:
    host = os.environ.get("AGORA_SMTP_HOST", "")
    if not host:
        return FakeEmailSender()
    return SmtpEmailSender(host, int(os.environ.get("AGORA_SMTP_PORT", "587") or 587),
                           os.environ.get("AGORA_SMTP_USER", ""), os.environ.get("AGORA_SMTP_PASSWORD", ""),
                           os.environ.get("AGORA_SMTP_FROM", "") or "Agora <no-reply@localhost>")


def get_email_sender() -> EmailSender:
    global _sender
    if _sender is None:
        _sender = _from_env()
    return _sender
