"""A shop that does not exist. For tests and for trying the tool out. Same options, same data."""

from __future__ import annotations

import random
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from email_marketing.connectors import (
    Checkout,
    Connector,
    ConnectorError,
    Consent,
    Customer,
    Event,
    Item,
    Order,
    Product,
)

START = datetime(2026, 1, 1, 9, tzinfo=timezone.utc)
FIRST = ("Ada", "Ben", "Clara", "David", "Emma", "Finn", "Grace", "Hugo", "Ida", "Jonas")
LAST = ("Berg", "Falk", "Hill", "Lane", "Moss", "North", "Reed", "Stone", "Vale", "Wood")
GOODS = (("Coffee", "9.90"), ("Tea", "7.50"), ("Mug", "14.00"), ("Kettle", "49.00"), ("Filter", "4.20"))


class Sample(Connector):
    def __init__(self, customers: int = 50) -> None:
        self.number = customers

    def _people(self) -> Iterator[tuple[int, random.Random, datetime]]:
        for index in range(self.number):
            # An own generator per person, so that the data does not depend on the order of the calls
            yield index, random.Random(index), START + timedelta(hours=7 * index)

    @staticmethod
    def _email(index: int) -> str:
        return f"{FIRST[index % 10]}.{LAST[index // 10 % 10]}.{index}@example.com"

    @staticmethod
    def _items(chance: random.Random) -> list[Item]:
        chosen = chance.sample(range(len(GOODS)), chance.randint(1, 3))
        return [Item(GOODS[i][0], chance.randint(1, 2), Decimal(GOODS[i][1]), product_id=str(i)) for i in chosen]

    def ping(self) -> str:
        return "Sample shop with invented data"

    def products(self, since: datetime | None) -> Iterator[Product]:
        for index, (title, price) in enumerate(GOODS):
            url = f"https://shop.example.com/{title.lower()}"
            yield Product(str(index), title, url, f"{url}.jpg", Decimal(price), "EUR", True)

    def customers(self, since: datetime | None) -> Iterator[Customer]:
        states = (None, "subscribed", "subscribed", "unsubscribed", "pending")
        for index, chance, moment in self._people():
            if since and moment < since:
                continue
            state = states[index % len(states)]
            consent = Consent(state, moment, state == "subscribed" and index % 2 == 0) if state else None
            language, country = chance.choice((("de", "DE"), ("en", "GB"), ("de", "AT")))
            first, last = FIRST[index % 10], LAST[index // 10 % 10]
            yield Customer(str(index), self._email(index), first, last, language, country, consent)

    def orders(self, since: datetime | None) -> Iterator[Order]:
        for index, chance, moment in self._people():
            placed = moment + timedelta(days=1)
            if index % 3 or (since and placed < since):
                continue
            items = self._items(chance)
            total = sum(item.quantity * item.unit_price for item in items)
            refunded = total if index % 12 == 0 else Decimal(0)
            number, email = f"#{1000 + index}", self._email(index)
            yield Order(str(index), number, email, placed, True, total, "EUR", refunded, items=items)

    def checkouts(self, since: datetime | None) -> Iterator[Checkout]:
        for index, chance, moment in self._people():
            started = moment + timedelta(days=2)
            if index % 4 or (since and started < since):
                continue
            items = self._items(chance)
            total = sum(item.quantity * item.unit_price for item in items)
            completed = started + timedelta(hours=1) if index % 8 == 0 else None
            url = f"https://shop.example.com/checkout/{index}"
            yield Checkout(str(index), self._email(index), url, started, total, "EUR", completed, items)

    def events(self, since: datetime | None) -> Iterator[Event]:
        for index, _, moment in self._people():
            happened = moment + timedelta(days=3)
            if index % 5 == 0 and not (since and happened < since):
                yield Event(str(index), self._email(index), "review_written", happened, {"stars": 1 + index % 5})


def create(options: dict[str, Any]) -> Sample:
    if set(options) - {"customers"} or type(options.get("customers", 0)) is not int:
        raise ConnectorError("The sample connector only knows the option customers, a whole number")
    return Sample(**options)
