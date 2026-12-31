"""The interface between the tool and a shop system.

A connector turns the data of its shop into the classes below. The rest of the tool only knows
these classes. A new shop system needs one module with a create() function and a line in CONNECTORS.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from importlib import import_module
from typing import Any

# Name in settings.toml -> module. Modules are only loaded when they are used.
CONNECTORS = {
    "sample": "email_marketing.connectors.sample",
    "shopify": "email_marketing.connectors.shopify",
}


class ConnectorError(Exception):
    """The shop cannot be read. The message must not contain credentials or customer data."""


@dataclass(frozen=True)
class Consent:
    """state is one of contacts.STATES. happened_at is None if the shop does not know the time."""

    state: str
    happened_at: datetime | None
    double_opt_in: bool = False


@dataclass(frozen=True)
class Customer:
    external_id: str
    email: str
    first_name: str | None = None
    last_name: str | None = None
    language: str | None = None
    country: str | None = None
    # None means: the shop knows of no consent. It must never be filled with a guess.
    consent: Consent | None = None
    email_valid: bool = True


@dataclass(frozen=True)
class Product:
    external_id: str
    title: str
    url: str | None
    image_url: str | None
    price: Decimal | None
    currency: str | None
    active: bool


@dataclass(frozen=True)
class Item:
    title: str
    quantity: int
    unit_price: Decimal
    variant: str | None = None
    product_id: str | None = None
    image_url: str | None = None


@dataclass(frozen=True)
class Order:
    external_id: str
    number: str
    email: str | None
    placed_at: datetime
    paid: bool
    total: Decimal
    currency: str
    refunded: Decimal = Decimal(0)
    cancelled_at: datetime | None = None
    items: list[Item] = field(default_factory=list)


@dataclass(frozen=True)
class Checkout:
    external_id: str
    email: str | None
    recovery_url: str
    started_at: datetime
    total: Decimal
    currency: str
    completed_at: datetime | None = None
    items: list[Item] = field(default_factory=list)


@dataclass(frozen=True)
class Event:
    external_id: str
    email: str
    type: str
    happened_at: datetime
    properties: dict[str, Any] = field(default_factory=dict)


class Connector:
    """Base class. A shop system overrides what it can deliver, the rest stays empty.

    since is None for everything, otherwise only what changed since then is needed. Returning more
    than that is allowed, because saving something twice changes nothing.
    """

    def ping(self) -> str:
        """Checks the access and returns the name of the shop."""
        raise NotImplementedError

    def products(self, since: datetime | None) -> Iterable[Product]:
        return ()

    def customers(self, since: datetime | None) -> Iterable[Customer]:
        return ()

    def orders(self, since: datetime | None) -> Iterable[Order]:
        return ()

    def checkouts(self, since: datetime | None) -> Iterable[Checkout]:
        return ()

    def events(self, since: datetime | None) -> Iterable[Event]:
        return ()

    def write_consent(self, external_id: str, state: str, happened_at: datetime, double_opt_in: bool) -> bool:
        """Saves a signup or a withdrawal in the shop. False means: try again later."""
        return True

    def verify_webhook(self, headers: Mapping[str, str], body: bytes) -> bool:
        """Whether a notice really comes from the shop. A genuine one only starts the next sync earlier."""
        return False


def create(kind: str, options: dict[str, Any]) -> Connector:
    if kind not in CONNECTORS:
        raise ConnectorError(f"Unknown connector {kind!r}. Available: {', '.join(sorted(CONNECTORS))}")
    return import_module(CONNECTORS[kind]).create(options)
