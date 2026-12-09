"""The SMTP sender (M3): TLS always (STARTTLS, or implicit TLS on 465), failures classified by whether the message
was handed to the relay, and the hand-off callback runs exactly once, right before DATA. No network: a fake SMTP."""
import smtplib
import ssl

import pytest

from agora.modules.waitlist import mailer

MAIL = mailer.Mail("ada@example.org", "Confirmez votre place sur la liste d’attente", "Bonjour\n.\nfin\n", {"List-Unsubscribe": "<https://x/y>"})
FROM = "Agora <no-reply@mail.agora-research.ca>"


class FakeSmtp:
    """Records every command; `script` maps a command name to a reply tuple or an exception to raise."""

    def __init__(self, script: dict, log: list, host: str, port: int, timeout: float = 0, context=None) -> None:
        self.script, self.log = script, log
        self.log.append(("connect", host, port, context is not None))
        if "connect" in script:
            raise script["connect"]

    def _do(self, name: str, default, *args):
        self.log.append((name, *args))
        r = self.script.get(name, default)
        if isinstance(r, BaseException):
            raise r
        return r

    def ehlo(self):
        return self._do("ehlo", (250, b"ok"))

    def starttls(self, context=None):
        assert isinstance(context, ssl.SSLContext) and context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
        return self._do("starttls", (220, b"go"))

    def login(self, user, password):
        return self._do("login", (235, b"ok"), user)

    def mail(self, addr):
        return self._do("mail", (250, b"ok"), addr)

    def rcpt(self, addr):
        return self._do("rcpt", (250, b"ok"), addr)

    def data(self, msg):
        return self._do("data", (250, b"queued"), msg)

    def quit(self):
        self.log.append(("quit",))

    def close(self):
        self.log.append(("close",))


def _sender(port=587, script=None, user="relay-user"):
    log: list = []
    script = script or {}

    def plain(host, port, timeout=0):
        return FakeSmtp(script, log, host, port, timeout)

    def implicit(host, port, timeout=0, context=None):
        assert isinstance(context, ssl.SSLContext) and context.verify_mode == ssl.CERT_REQUIRED
        return FakeSmtp(script, log, host, port, timeout, context)

    s = mailer.SmtpSender("smtp.agora-research.ca", port, user, "pw", FROM, smtp_factory=plain, smtp_ssl_factory=implicit)
    return s, log


def _names(log):
    return [e[0] for e in log]


def test_starttls_before_anything_else_and_hand_off_right_before_data():
    s, log = _sender()
    calls = []

    def hand_off():
        calls.append(_names(log)[-1])
        return True

    s.send(MAIL, hand_off)
    assert _names(log) == ["connect", "ehlo", "starttls", "ehlo", "login", "mail", "rcpt", "data", "quit"]
    assert calls == ["rcpt"]  # exactly once, after RCPT, before DATA
    assert log[0][3] is False  # plain socket first, then STARTTLS
    assert ("mail", "no-reply@mail.agora-research.ca") in log and ("rcpt", "ada@example.org") in log
    raw = log[_names(log).index("data")][1]
    assert b"From: Agora <no-reply@mail.agora-research.ca>" in raw and b"@mail.agora-research.ca>" in raw.split(b"Message-ID:")[1][:80]
    assert b"\r\n" in raw and b"=?utf-8?" in raw.lower()  # SMTP line endings, encoded French subject


def test_port_465_uses_implicit_tls_without_starttls():
    s, log = _sender(port=465)
    s.send(MAIL, lambda: True)
    assert log[0] == ("connect", "smtp.agora-research.ca", 465, True)
    assert "starttls" not in _names(log) and "data" in _names(log)


def test_no_starttls_offered_means_nothing_is_sent_in_clear():
    s, log = _sender(script={"starttls": smtplib.SMTPNotSupportedError("STARTTLS extension not supported by server.")})
    with pytest.raises(mailer.NotSent):
        s.send(MAIL, lambda: True)
    assert not {"login", "mail", "rcpt", "data"} & set(_names(log))


@pytest.mark.parametrize("script,err", [
    ({"connect": ConnectionRefusedError(111, "refused")}, mailer.NotSent),
    ({"connect": TimeoutError()}, mailer.NotSent),
    ({"starttls": ssl.SSLCertVerificationError("bad cert")}, mailer.NotSent),
    ({"login": smtplib.SMTPAuthenticationError(535, b"bad credentials")}, mailer.NotSent),
    ({"mail": (550, b"sender refused")}, mailer.NotSent),  # our configuration, not the recipient: try later
    ({"rcpt": (450, b"mailbox busy")}, mailer.NotSent),
    ({"rcpt": (550, b"no such user ada@example.org")}, mailer.Refused),
    ({"data": smtplib.SMTPDataError(451, b"try later")}, mailer.NotSent),  # DATA command refused: no content sent
    ({"data": smtplib.SMTPDataError(554, b"no")}, mailer.Refused),
    ({"data": (451, b"not accepted")}, mailer.NotSent),  # explicit answer after the content: not accepted
    ({"data": (554, b"rejected")}, mailer.Refused),
    ({"data": smtplib.SMTPServerDisconnected("lost")}, mailer.MaybeSent),  # may have been accepted
    ({"data": TimeoutError()}, mailer.MaybeSent),
])
def test_failures_are_classified(script, err):
    s, _log = _sender(script=script)
    handed = []
    with pytest.raises(err) as exc:
        s.send(MAIL, lambda: handed.append(1) or True)
    assert "ada@example.org" not in str(exc.value) and "ada" not in repr(exc.value)  # never the address or reply text
    before_data = err is not mailer.MaybeSent and "data" not in script
    assert (handed == []) == before_data


def test_hand_off_refused_sends_nothing():
    s, log = _sender()
    with pytest.raises(mailer.NotSent):
        s.send(MAIL, lambda: False)
    assert "data" not in _names(log)


def test_no_login_without_a_user():
    s, log = _sender(user="")
    s.send(MAIL, lambda: True)
    assert "login" not in _names(log)
