"""Outgoing waitlist e-mail behind a small client. Default: a fake that records (tests, dev). The real sender is SMTP,
used only when AGORA_WAITLIST_EMAIL=smtp AND AGORA_SMTP_HOST is set (the same AGORA_SMTP_* settings as the
notifications e-mail, so operators configure one relay). Nothing here touches the network in tests or dev.

TLS always: implicit TLS on port 465, STARTTLS on any other port (refused by the server = nothing is sent), with the
default context (certificate and host name verified). Never a plain-text submission.

Failures say whether the message may have reached the relay, so the job can keep the at-most-one promise:
- `NotSent`: certainly not accepted (connection, TLS, login, sender refused, a 4xx answer): try again later.
- `Refused`: the relay permanently refused the recipient or the message (5xx): nothing delivered; do not retry.
- `MaybeSent`: the connection failed while or after the content was transmitted: the relay may have accepted it.
`hand_off` is called exactly once, after the recipient was accepted and right before DATA; if it returns False
nothing is sent (`NotSent`). Exception messages carry a stage and a code only, never an address or reply text.

Why not the notifications e-mail outbox: it is keyed by member id and looks the address up at send time; waitlist
addresses belong to people who are not members, and notifications.api offers no send-to-address function.
"""
from __future__ import annotations

import contextlib
import logging
import os
import smtplib
import ssl
from collections.abc import Callable
from dataclasses import dataclass, field
from email import policy
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr
from typing import Any

from .config import real_email, smtp_port, waitlist_settings

log = logging.getLogger("agora.waitlist")
DEFAULT_FROM = "Agora <no-reply@localhost>"  # development only; production refuses it (config.mail_problems)
HandOff = Callable[[], bool]


@dataclass
class Mail:
    to: str
    subject: str
    text: str
    headers: dict[str, str] = field(default_factory=dict)


class SendError(Exception):
    def __init__(self, code: int | None = None, stage: str = "") -> None:
        self.code, self.stage = code, stage
        super().__init__(f"{stage or 'send'}: {code if code is not None else 'no reply'}")


class NotSent(SendError):
    """Certainly not accepted by the relay; safe to try again later."""


class Refused(SendError):
    """Permanently refused (5xx) for this recipient or message; nothing was delivered."""


class MaybeSent(SendError):
    """The connection failed while or after the content was transmitted; the relay may have accepted it."""


class Sender:
    name = "base"

    def send(self, mail: Mail, hand_off: HandOff | None = None) -> None:  # pragma: no cover - interface
        raise NotImplementedError


class FakeSender(Sender):
    """Keeps messages in memory; never sends. Tests: `fail_with` raises before the hand-off (nothing reached the
    relay), `fail_after_hand_off` raises after it (the relay may have the message)."""

    name = "fake"

    def __init__(self) -> None:
        self.sent: list[Mail] = []
        self.fail_with: Exception | None = None
        self.fail_after_hand_off: Exception | None = None

    def send(self, mail: Mail, hand_off: HandOff | None = None) -> None:
        if self.fail_with is not None:
            raise self.fail_with
        if hand_off is not None and not hand_off():
            raise NotSent(stage="hand-off")
        if self.fail_after_hand_off is not None:
            raise self.fail_after_hand_off
        self.sent.append(mail)
        log.info("waitlist e-mail recorded by the fake sender (not sent)")  # never the address or the body


def _refusal(code: int, stage: str) -> SendError:
    return Refused(code, stage) if 500 <= code < 600 else NotSent(code, stage)


class SmtpSender(Sender):
    name = "smtp"

    def __init__(self, host: str, port: int = 587, user: str = "", password: str = "", sender: str = DEFAULT_FROM,
                 timeout: float = 15.0, smtp_factory: Any = smtplib.SMTP, smtp_ssl_factory: Any = smtplib.SMTP_SSL) -> None:
        self.host, self.port, self.user, self.password = host, port, user, password
        self.sender, self.timeout = sender, timeout
        self.smtp_factory, self.smtp_ssl_factory = smtp_factory, smtp_ssl_factory

    @property
    def envelope_from(self) -> str:
        return parseaddr(self.sender)[1]

    def build(self, mail: Mail) -> EmailMessage:
        msg = EmailMessage()
        msg["From"] = self.sender
        msg["To"] = mail.to
        msg["Subject"] = mail.subject
        msg["Date"] = formatdate(localtime=False)
        msg["Message-ID"] = make_msgid(domain=self.envelope_from.rsplit("@", 1)[-1] or "localhost")
        for k, v in mail.headers.items():
            msg[k] = v
        msg.set_content(mail.text)
        return msg

    def _connect(self) -> Any:
        """A TLS connection or an exception: implicit TLS on 465, else STARTTLS (a server without it raises)."""
        context = ssl.create_default_context()
        if self.port == 465:
            conn = self.smtp_ssl_factory(self.host, self.port, timeout=self.timeout, context=context)
            conn.ehlo()
            return conn
        conn = self.smtp_factory(self.host, self.port, timeout=self.timeout)
        try:
            conn.ehlo()
            conn.starttls(context=context)
            conn.ehlo()
        except BaseException:
            _close(conn)
            raise
        return conn

    def send(self, mail: Mail, hand_off: HandOff | None = None) -> None:
        data = self.build(mail).as_bytes(policy=policy.SMTP)
        try:
            conn = self._connect()
        except Exception as exc:  # noqa: BLE001 - refused, timeout, TLS, no STARTTLS: nothing was sent
            raise NotSent(stage=f"connect/{type(exc).__name__}") from None
        try:
            self._transmit(conn, mail.to, data, hand_off)
        finally:
            _close(conn)

    def _transmit(self, conn: Any, to: str, data: bytes, hand_off: HandOff | None) -> None:
        try:
            if self.user:
                conn.login(self.user, self.password)
            code, _ = conn.mail(self.envelope_from)
            if code != 250:
                raise NotSent(code, "sender")  # our configuration, not the recipient: try again later
            code, _ = conn.rcpt(to)
            if code not in (250, 251):
                raise _refusal(code, "recipient")
            if hand_off is not None and not hand_off():
                raise NotSent(stage="hand-off")
        except SendError:
            raise
        except Exception as exc:  # noqa: BLE001 - login, disconnects, timeouts, the hand-off's own failure
            raise NotSent(stage=f"before-data/{type(exc).__name__}") from None
        try:
            code, _ = conn.data(data)
        except smtplib.SMTPDataError as exc:  # the DATA command itself was refused: no content went out
            raise _refusal(exc.smtp_code, "data-command") from None
        except Exception as exc:  # noqa: BLE001 - the content may have been accepted
            raise MaybeSent(stage=f"data/{type(exc).__name__}") from None
        if code != 250:
            raise _refusal(code, "data")


def _close(conn: Any) -> None:
    try:
        conn.quit()
    except Exception:  # noqa: BLE001 - already gone
        with contextlib.suppress(Exception):
            conn.close()


_sender: Sender | None = None


def set_sender(sender: Sender | None) -> None:
    """Override (tests). None resets to the default chosen from the environment."""
    global _sender
    _sender = sender


def _from_env() -> Sender:
    if not real_email(waitlist_settings()):
        return FakeSender()
    return SmtpSender(os.environ["AGORA_SMTP_HOST"].strip(), smtp_port() or 587,
                      os.environ.get("AGORA_SMTP_USER", ""), os.environ.get("AGORA_SMTP_PASSWORD", ""),
                      os.environ.get("AGORA_SMTP_FROM", "").strip() or DEFAULT_FROM)


def get_sender() -> Sender:
    global _sender
    if _sender is None:
        _sender = _from_env()
    return _sender
