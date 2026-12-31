"""Settings of one installation.

Everything that differs between shops is read from settings.toml. Credentials are never read from
there, only from the environment or a .env file next to it.
"""

from __future__ import annotations

import os
import re
import sys
from dataclasses import MISSING, dataclass, field, fields
from pathlib import Path
from typing import Any, get_args, get_origin, get_type_hints
from zoneinfo import ZoneInfo

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

ENV_PREFIX = "EMAIL_MARKETING_"
_ADDRESS = re.compile(r"[^@\s<>,;]+@[^@\s<>,;]+\.[^@\s<>,;]+")
_TIME = re.compile(r"([01]\d|2[0-3]):[0-5]\d")
_COLOR = re.compile(r"#[0-9a-fA-F]{6}")


class SettingsError(Exception):
    """The settings are missing or wrong. The message says what to change."""


def is_address(value: str) -> bool:
    return len(value) <= 254 and _ADDRESS.fullmatch(value) is not None


@dataclass(frozen=True)
class Shop:
    name: str
    url: str
    timezone: str
    languages: list[str]
    default_language: str


@dataclass(frozen=True)
class Sender:
    name: str
    address: str
    reply_to: str
    postal_address: str


@dataclass(frozen=True)
class Design:
    logo_url: str = ""
    primary_color: str = "#1a56db"
    text_color: str = "#1f2937"
    background_color: str = "#f3f4f6"


@dataclass(frozen=True)
class Sending:
    test_mode: bool = True
    test_recipients: list[str] = field(default_factory=list)
    max_per_hour: int = 200
    max_per_day: int = 1000
    max_per_contact_and_week: int = 3
    window_start: str = "08:00"
    window_end: str = "21:00"


@dataclass(frozen=True)
class Mail:
    transport: str = "file"
    host: str = ""
    port: int = 587
    security: str = "starttls"
    username: str = ""
    provider: str = "none"
    folder: str = "outbox"


@dataclass(frozen=True)
class Web:
    public_url: str = "http://localhost:8025"
    host: str = "127.0.0.1"
    port: int = 8025
    behind_proxy: bool = False
    allowed_origins: list[str] = field(default_factory=list)
    privacy_url: str = ""


@dataclass(frozen=True)
class Tracking:
    clicks: bool = True
    opens: bool = False
    utm: bool = True
    attribution_days: int = 5


@dataclass(frozen=True)
class Sync:
    every_minutes: int = 10
    write_consent: bool = False


@dataclass(frozen=True)
class Privacy:
    delete_unconfirmed_days: int = 30
    delete_history_days: int = 1095


@dataclass(frozen=True)
class Consent:
    require_double_opt_in: bool = True


@dataclass(frozen=True)
class Database:
    name: str
    user: str
    host: str = "localhost"
    port: int = 3306


@dataclass(frozen=True)
class Connector:
    type: str
    options: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Settings:
    shop: Shop
    sender: Sender
    database: Database
    connector: Connector
    design: Design = field(default_factory=Design)
    sending: Sending = field(default_factory=Sending)
    consent: Consent = field(default_factory=Consent)
    mail: Mail = field(default_factory=Mail)
    web: Web = field(default_factory=Web)
    tracking: Tracking = field(default_factory=Tracking)
    sync: Sync = field(default_factory=Sync)
    privacy: Privacy = field(default_factory=Privacy)


def load(path: str | Path = "settings.toml") -> Settings:
    """Reads and checks the settings. Also loads the .env file in the same folder."""
    path = Path(path)
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SettingsError(f"{path} not found. Copy settings.example.toml and adapt it.") from None
    except tomllib.TOMLDecodeError as error:
        raise SettingsError(f"{path} is not valid TOML: {error}") from None
    load_env(path.parent / ".env")
    return parse(data)


def parse(data: dict[str, Any]) -> Settings:
    settings = _section(Settings, data, "")
    _check(settings)
    return settings


def _section(cls: type, data: Any, path: str) -> Any:
    """Builds a dataclass from a table. Unknown names are errors, so that typing mistakes show up."""
    if not isinstance(data, dict):
        raise SettingsError(f"[{path}] has to be a table")
    hints = get_type_hints(cls)
    where = f"{path}." if path else ""
    unknown = sorted(set(data) - set(hints))
    if unknown:
        raise SettingsError("Unknown setting: " + ", ".join(where + name for name in unknown))
    values = {}
    for item in fields(cls):
        if item.name in data:
            values[item.name] = _value(hints[item.name], data[item.name], where + item.name)
        elif item.default is MISSING and item.default_factory is MISSING:
            raise SettingsError(f"Missing setting: {where}{item.name}")
    return cls(**values)


def _value(kind: Any, value: Any, path: str) -> Any:
    if hasattr(kind, "__dataclass_fields__"):
        return _section(kind, value, path)
    if get_origin(kind) is list:
        if not isinstance(value, list):
            raise SettingsError(f"{path} has to be a list")
        return [_value(get_args(kind)[0], entry, path) for entry in value]
    if get_origin(kind) is dict:
        if not isinstance(value, dict):
            raise SettingsError(f"[{path}] has to be a table")
        return dict(value)
    # bool is a kind of int in Python, so compare the exact type
    if type(value) is not kind:
        names = {str: "text", int: "a whole number", bool: "true or false"}
        raise SettingsError(f"{path} has to be {names[kind]}")
    return value


def _check(settings: Settings) -> None:
    shop, sender, design, sending = settings.shop, settings.sender, settings.design, settings.sending
    for path, value in (
        ("shop.name", shop.name),
        ("sender.name", sender.name),
        ("sender.postal_address", sender.postal_address),
        ("database.name", settings.database.name),
        ("database.user", settings.database.user),
    ):
        if not value.strip():
            raise SettingsError(f"{path} must not be empty")
    if not shop.url.startswith("https://"):
        raise SettingsError("shop.url has to start with https://")
    try:
        ZoneInfo(shop.timezone)
    except (KeyError, ValueError, OSError):
        raise SettingsError(f"shop.timezone is unknown: {shop.timezone!r}") from None
    if shop.default_language not in shop.languages:
        raise SettingsError("shop.default_language has to be one of shop.languages")
    for path, value in (("sender.address", sender.address), ("sender.reply_to", sender.reply_to)):
        if not is_address(value):
            raise SettingsError(f"{path} is not a mail address")
    if not all(is_address(address) for address in sending.test_recipients):
        raise SettingsError("sending.test_recipients contains something that is not a mail address")
    # Names end up in mail headers, where a line break could add headers of its own
    if any(mark in shop.name + sender.name for mark in "\r\n"):
        raise SettingsError("shop.name and sender.name must not contain line breaks")
    for name in ("primary_color", "text_color", "background_color"):
        if not _COLOR.fullmatch(getattr(design, name)):
            raise SettingsError(f"design.{name} has to look like #1a56db")
    if design.logo_url and not design.logo_url.startswith("https://"):
        raise SettingsError("design.logo_url has to start with https://")
    for name in ("max_per_hour", "max_per_day", "max_per_contact_and_week"):
        if getattr(sending, name) < 1:
            raise SettingsError(f"sending.{name} has to be at least 1")
    if sending.max_per_hour > sending.max_per_day:
        raise SettingsError("sending.max_per_hour must not be higher than sending.max_per_day")
    for path, port in (
        ("database.port", settings.database.port),
        ("mail.port", settings.mail.port),
        ("web.port", settings.web.port),
    ):
        if not 1 <= port <= 65535:
            raise SettingsError(f"{path} has to be between 1 and 65535")
    if not (_TIME.fullmatch(sending.window_start) and _TIME.fullmatch(sending.window_end)):
        raise SettingsError("sending.window_start and sending.window_end have to look like 08:00")
    if sending.window_start >= sending.window_end:
        raise SettingsError("sending.window_start has to be earlier than sending.window_end")
    _check_mail_and_web(settings)


def _check_mail_and_web(settings: Settings) -> None:
    mail, web = settings.mail, settings.web
    for path, value, allowed in (
        ("mail.transport", mail.transport, ("file", "smtp")),
        ("mail.security", mail.security, ("starttls", "tls")),
        ("mail.provider", mail.provider, ("none", "brevo", "mailgun", "postmark", "ses")),
    ):
        if value not in allowed:
            raise SettingsError(f"{path} has to be one of: {', '.join(allowed)}")
    if mail.transport == "smtp" and not mail.host:
        raise SettingsError("mail.host is missing")
    local = re.match(r"http://(localhost|127\.0\.0\.1)(:\d+)?$", web.public_url)
    if not local and not re.fullmatch(r"https://[^/\s]+", web.public_url):
        raise SettingsError("web.public_url has to look like https://news.example.com, without a path")
    if local and mail.transport == "smtp" and not settings.sending.test_mode:
        raise SettingsError("web.public_url is only reachable on this computer, so nobody could unsubscribe")
    if web.privacy_url and not web.privacy_url.startswith("https://"):
        raise SettingsError("web.privacy_url has to start with https://")
    if not all(re.fullmatch(r"https://[^/\s]+", origin) for origin in web.allowed_origins):
        raise SettingsError("web.allowed_origins has to look like https://shop.example.com, without a path")
    for path, number, low in (
        ("tracking.attribution_days", settings.tracking.attribution_days, 1),
        ("sync.every_minutes", settings.sync.every_minutes, 1),
        ("privacy.delete_unconfirmed_days", settings.privacy.delete_unconfirmed_days, 7),
        ("privacy.delete_history_days", settings.privacy.delete_history_days, 30),
    ):
        if number < low:
            raise SettingsError(f"{path} has to be at least {low}")


def load_env(path: str | Path) -> None:
    """Reads KEY=value lines into the environment. Variables that already exist win."""
    try:
        lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        return
    for line in lines:
        key, separator, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if not separator or key.startswith("#"):
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(key, value)


def credential(name: str) -> str:
    """A password or key from the environment, for example credential("DATABASE_PASSWORD")."""
    value = os.environ.get(ENV_PREFIX + name, "")
    if not value:
        raise SettingsError(f"{ENV_PREFIX}{name} is not set. Add it to .env.")
    return value
