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
    if not 1 <= settings.database.port <= 65535:
        raise SettingsError("database.port has to be between 1 and 65535")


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
