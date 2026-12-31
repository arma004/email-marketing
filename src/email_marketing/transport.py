"""Hands a finished mail to a delivery provider, or to a folder while testing."""

from __future__ import annotations

import re
import secrets
import smtplib
import ssl
from dataclasses import dataclass
from email.headerregistry import Address
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import format_datetime
from pathlib import Path

from email_marketing import __version__
from email_marketing.database import now
from email_marketing.render import Rendered, one_line
from email_marketing.settings import Settings, credential


class Rejected(Exception):
    """This one mail was refused and surely not sent. code never contains an address."""

    def __init__(self, code: str, permanent: bool, bad_address: bool = False) -> None:
        super().__init__(code)
        self.code, self.permanent, self.bad_address = code, permanent, bad_address


class Unavailable(Exception):
    """The provider cannot be used right now. Nothing was sent."""


class Unclear(Exception):
    """The connection broke at the last moment. The mail may have been sent."""


@dataclass(frozen=True)
class Envelope:
    message: EmailMessage
    recipient: str
    reference: str


def new_reference(settings: Settings) -> str:
    return f"{secrets.token_hex(16)}@{settings.sender.address.rsplit('@', 1)[1]}"


def compose(
    settings: Settings,
    recipient: str,
    rendered: Rendered,
    language: str,
    reference: str,
    unsubscribe_url: str = "",
    stream: str = "",
) -> Envelope:
    message = EmailMessage(policy=SMTP.clone(max_line_length=200))
    sender = settings.sender
    message["From"] = Address(one_line(sender.name), addr_spec=sender.address)
    message["To"] = Address(addr_spec=ascii_address(recipient))
    if sender.reply_to != sender.address:
        message["Reply-To"] = Address(addr_spec=sender.reply_to)
    message["Subject"] = one_line(rendered.subject)
    message["Date"] = format_datetime(now())
    message["Message-ID"] = f"<{reference}>"
    message["Content-Language"] = re.sub(r"[^A-Za-z-]", "", language) or "en"
    message["X-Mailer"] = f"email-marketing {__version__}"
    if unsubscribe_url:
        # Gmail and others show their own button for these two (RFC 8058)
        message["List-Unsubscribe"] = f"<{unsubscribe_url}>"
        message["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
        message["List-Id"] = f"<{stream or 'news'}.{sender.address.rsplit('@', 1)[1]}>"
    if settings.mail.provider == "postmark":
        message["X-PM-KeepID"] = "true"
    message.set_content(rendered.text, cte="quoted-printable")
    message.add_alternative(rendered.html, subtype="html", cte="quoted-printable")
    return Envelope(message, ascii_address(recipient), reference)


def ascii_address(address: str) -> str:
    local, domain = address.rsplit("@", 1)
    try:
        local.encode("ascii")
        return f"{local}@{domain.encode('idna').decode() if not domain.isascii() else domain}"
    except UnicodeError:
        raise Rejected("address cannot be mailed", permanent=True) from None


class FileTransport:
    """Writes mails into a folder. Nothing leaves the computer."""

    def __init__(self, folder: str | Path) -> None:
        self.folder = Path(folder)

    def send(self, envelope: Envelope) -> str:
        self.folder.mkdir(parents=True, exist_ok=True)
        name = f"{now():%Y%m%d-%H%M%S}-{envelope.reference.split('@')[0][:12]}.eml"
        (self.folder / name).write_bytes(envelope.message.as_bytes())
        return ""

    def close(self) -> None:
        pass


class SmtpTransport:
    def __init__(self, settings: Settings, password: str) -> None:
        self.settings, self.password = settings, password
        self.server: smtplib.SMTP | None = None

    def _connect(self) -> smtplib.SMTP:
        if self.server is not None:
            try:
                if self.server.noop()[0] == 250:
                    return self.server
            except (smtplib.SMTPException, OSError):
                pass
            self.close()
        mail = self.settings.mail
        context = ssl.create_default_context()
        try:
            if mail.security == "tls":
                server: smtplib.SMTP = smtplib.SMTP_SSL(mail.host, mail.port, timeout=30, context=context)
            else:
                server = smtplib.SMTP(mail.host, mail.port, timeout=30)
                server.starttls(context=context)
            if mail.username:
                server.login(mail.username, self.password)
        except smtplib.SMTPAuthenticationError as error:
            raise Unavailable(f"login refused ({error.smtp_code})") from None
        except (smtplib.SMTPException, OSError) as error:
            raise Unavailable(f"no connection ({type(error).__name__})") from None
        self.server = server
        return server

    def send(self, envelope: Envelope) -> str:
        """Sends one mail and returns the id that the provider gave it."""
        server = self._connect()
        content = envelope.message.as_bytes()
        try:
            code, answer = server.mail(self.settings.sender.address)
            if code != 250:
                self._reset()
                raise Unavailable(f"sender refused ({_code(code, answer)})")
            code, answer = server.rcpt(envelope.recipient)
            if code not in (250, 251):
                self._reset()
                raise Rejected(_code(code, answer), code >= 500, _is_bad_address(answer))
        except (smtplib.SMTPException, OSError) as error:
            self.close()
            raise Unavailable(f"connection lost ({type(error).__name__})") from None
        try:
            code, answer = server.data(content)
        except smtplib.SMTPDataError as error:
            self._reset()
            raise Rejected(_code(error.smtp_code, error.smtp_error), error.smtp_code >= 500) from None
        except (smtplib.SMTPException, OSError) as error:
            self.close()
            raise Unclear(type(error).__name__) from None
        if code != 250:
            self._reset()
            raise Rejected(_code(code, answer), code >= 500)
        return _provider_id(answer)

    def _reset(self) -> None:
        try:
            if self.server is not None:
                self.server.rset()
        except (smtplib.SMTPException, OSError):
            self.close()

    def close(self) -> None:
        if self.server is not None:
            try:
                self.server.quit()
            except (smtplib.SMTPException, OSError):
                self.server.close()
            self.server = None


def _text(answer: bytes | str) -> str:
    return answer.decode("ascii", "replace") if isinstance(answer, bytes) else str(answer)


def _code(code: int, answer: bytes | str) -> str:
    """The numbers of an answer. The text is left out, because it often repeats the address."""
    extended = re.match(r"\s*([245]\.\d{1,3}\.\d{1,3})\b", _text(answer))
    return f"{code} {extended[1]}" if extended else str(code)


def _is_bad_address(answer: bytes | str) -> bool:
    """5.1.1, 5.1.2, 5.1.3 and 5.1.10 mean: this address does not exist."""
    return re.match(r"\s*5\.1\.(1|2|3|10)\b", _text(answer)) is not None


def _provider_id(answer: bytes | str) -> str:
    """Amazon SES answers with "Ok <id>". Its reports only name this id."""
    match = re.match(r"\s*(?:2\.0\.0\s+)?ok:?\s+<?([\x21-\x7e]{8,190}?)>?\s*$", _text(answer), re.I)
    return match[1] if match else ""


def create(settings: Settings) -> FileTransport | SmtpTransport:
    if settings.mail.transport == "file":
        return FileTransport(settings.mail.folder)
    return SmtpTransport(settings, credential("SMTP_PASSWORD") if settings.mail.username else "")
