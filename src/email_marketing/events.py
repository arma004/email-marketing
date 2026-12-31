"""Things that happened to a contact. Segments ask for them, and flows start from them."""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from pymysql.connections import Connection

from email_marketing.database import execute, now, to_json, to_utc

# Older events are history. They count for segments, but must not start a flow.
FRESH = timedelta(days=2)

# Names that the tool uses itself. Other programs can add their own.
KNOWN = (
    "signup_confirmed", "list_joined", "checkout_started", "order_placed", "order_refunded",
    "mail_received", "mail_opened", "mail_clicked",
)  # fmt: skip


def record(
    connection: Connection,
    contact_id: int,
    kind: str,
    source: str,
    external_id: str | None = None,
    happened_at: datetime | None = None,
    properties: dict[str, Any] | None = None,
    message_id: int | None = None,
    imported: bool = False,
) -> bool:
    """Saves an event once. Returns False if it was known already."""
    moment = now() if happened_at is None else min(to_utc(happened_at), now())
    return (
        execute(
            connection,
            "INSERT INTO events (source, external_id, contact_id, message_id, type, happened_at, imported, properties)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON DUPLICATE KEY UPDATE id = id",
            source,
            (external_id or secrets.token_hex(16))[:191],
            contact_id,
            message_id,
            kind[:100],
            moment,
            imported or moment < now() - FRESH,
            to_json(properties) if properties else None,
        )
        == 1
    )


def aware(moment: datetime) -> datetime:
    """A time from the database, with its time zone."""
    return moment.replace(tzinfo=timezone.utc)
