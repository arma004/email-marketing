"""Copies the data of a shop into the database. Running it twice gives the same result."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from typing import Any

from pymysql.connections import Connection

from email_marketing import contacts, database
from email_marketing.connectors import Checkout, Connector, Customer, Event, Order, Product

# Read a little more than needed, in case clocks differ or a change was still being saved
OVERLAP = timedelta(minutes=10)
BATCH = 200


def run(connection: Connection, source: str, connector: Connector, full: bool = False) -> dict[str, tuple[int, int]]:
    """Reads everything that changed since the last run. Returns saved and skipped rows per kind."""
    result = {}
    with database.lock(connection, "sync"):
        for kind, save in SAVE.items():
            started = datetime.now(timezone.utc)
            since = None if full else _synced_until(connection, source, kind)
            saved = skipped = 0
            try:
                for row in getattr(connector, kind)(since):
                    if save(connection, source, row):
                        saved += 1
                    else:
                        skipped += 1
                    if (saved + skipped) % BATCH == 0:
                        connection.commit()
                # Only now, so that an interrupted run is repeated from the old time
                _remember(connection, source, kind, started - OVERLAP)
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
            result[kind] = (saved, skipped)
    return result


def _synced_until(connection: Connection, source: str, kind: str) -> datetime | None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT synced_until FROM sync_state WHERE source = %s AND kind = %s", (source, kind))
        row = cursor.fetchone()
    return row["synced_until"].replace(tzinfo=timezone.utc) if row else None


def _remember(connection: Connection, source: str, kind: str, moment: datetime) -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO sync_state (source, kind, synced_until) VALUES (%s, %s, %s)"
            " ON DUPLICATE KEY UPDATE synced_until = VALUES(synced_until)",
            (source, kind, database.to_utc(moment)),
        )


def _upsert(connection: Connection, table: str, values: dict[str, Any]) -> int:
    """Inserts a row or updates the one with the same source and external_id. Returns its id."""
    names = ", ".join(values)
    marks = ", ".join(["%s"] * len(values))
    updates = ", ".join(f"{name} = VALUES({name})" for name in values)
    with connection.cursor() as cursor:
        cursor.execute(
            f"INSERT INTO {table} ({names}) VALUES ({marks})"
            f" ON DUPLICATE KEY UPDATE id = LAST_INSERT_ID(id), {updates}",
            tuple(values.values()),
        )
        return cursor.lastrowid


def _contact(connection: Connection, email: str | None, **details: Any) -> int | None:
    """The contact for an address. None if there is no usable one, or if the person was erased."""
    try:
        if not email or contacts.is_erased(connection, email):
            return None
    except ValueError:
        return None
    return contacts.save(connection, email, **details)


def save_product(connection: Connection, source: str, product: Product) -> bool:
    values = asdict(product)
    values["title"] = product.title[:500]
    _upsert(connection, "products", {"source": source, **values})
    return True


def save_customer(connection: Connection, source: str, customer: Customer) -> bool:
    contact = _contact(
        connection,
        customer.email,
        first_name=(customer.first_name or "")[:255],
        last_name=(customer.last_name or "")[:255],
        language=(customer.language or "")[:20],
        country=customer.country if customer.country and len(customer.country) == 2 else None,
    )
    if contact is None:
        return False
    contacts.link(connection, source, customer.external_id, contact)
    if customer.consent:
        consent = customer.consent
        contacts.record_consent(
            connection, contact, consent.state, source, consent.happened_at, consent.double_opt_in
        )
    if not customer.email_valid:
        contacts.suppress(connection, customer.email, "invalid")
    return True


def save_order(connection: Connection, source: str, order: Order) -> bool:
    number = _upsert(
        connection,
        "orders",
        {
            "source": source,
            "external_id": order.external_id,
            "contact_id": _contact(connection, order.email),
            "number": order.number,
            "placed_at": database.to_utc(order.placed_at),
            "paid": order.paid,
            "cancelled_at": database.to_utc(order.cancelled_at),
            "total": order.total,
            "refunded": order.refunded,
            "currency": order.currency,
        },
    )
    with connection.cursor() as cursor:
        cursor.execute("DELETE FROM order_items WHERE order_id = %s", (number,))
        cursor.executemany(
            "INSERT INTO order_items (order_id, product_external_id, title, variant, quantity, unit_price)"
            " VALUES (%s, %s, %s, %s, %s, %s)",
            [
                (number, i.product_id, i.title[:500], i.variant and i.variant[:500], i.quantity, i.unit_price)
                for i in order.items
            ],
        )
    return True


def save_checkout(connection: Connection, source: str, checkout: Checkout) -> bool:
    contact = _contact(connection, checkout.email)
    if contact is None:
        return False
    _upsert(
        connection,
        "checkouts",
        {
            "source": source,
            "external_id": checkout.external_id,
            "contact_id": contact,
            "recovery_url": checkout.recovery_url,
            "started_at": database.to_utc(checkout.started_at),
            "completed_at": database.to_utc(checkout.completed_at),
            "total": checkout.total,
            "currency": checkout.currency,
            "items": json.dumps([asdict(item) for item in checkout.items], default=str, ensure_ascii=False),
        },
    )
    return True


def save_event(connection: Connection, source: str, event: Event) -> bool:
    contact = _contact(connection, event.email)
    if contact is None:
        return False
    _upsert(
        connection,
        "events",
        {
            "source": source,
            "external_id": event.external_id,
            "contact_id": contact,
            "type": event.type,
            "happened_at": database.to_utc(event.happened_at),
            "properties": json.dumps(event.properties, default=str, ensure_ascii=False),
        },
    )
    return True


SAVE: dict[str, Callable[[Connection, str, Any], bool]] = {
    "products": save_product,
    "customers": save_customer,
    "orders": save_order,
    "checkouts": save_checkout,
    "events": save_event,
}
