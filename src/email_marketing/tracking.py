"""Clicks, opens and the orders that follow from them."""

from __future__ import annotations

import re
from datetime import timedelta
from typing import Any

from pymysql.connections import Connection

from email_marketing import events, tokens
from email_marketing.database import execute, now, row, rows
from email_marketing.settings import Settings

# Security programs open every link of a mail within seconds. They are not readers.
_ROBOT = re.compile(
    r"bot|crawl|spider|scan|preview|proofpoint|mimecast|barracuda|safelinks|python-|curl|wget|headless", re.I
)
_TOO_FAST = timedelta(seconds=5)


def _message(connection: Connection, number: int) -> dict[str, Any] | None:
    return row(connection, "SELECT id, contact_id, campaign_id, flow_id, sent_at FROM messages WHERE id = %s", number)


def _is_reader(message: dict[str, Any], agent: str) -> bool:
    return bool(agent) and not _ROBOT.search(agent) and message["sent_at"] and now() - message["sent_at"] >= _TOO_FAST


def click(connection: Connection, token: str, agent: str) -> str:
    """Returns the address behind a link and counts the click. Raises TokenError for a changed link."""
    number, url = tokens.read("click", token)
    message = _message(connection, number)
    if message and _is_reader(message, agent):
        execute(connection, "UPDATE messages SET clicked_at = COALESCE(clicked_at, %s) WHERE id = %s", now(), number)
        events.record(
            connection,
            message["contact_id"],
            "mail_clicked",
            "tracking",
            properties={"url": url[:500], "campaign_id": message["campaign_id"], "flow_id": message["flow_id"]},
            message_id=number,
        )
    return url


def open_(connection: Connection, token: str, agent: str) -> None:
    number = tokens.read("open", token)
    message = _message(connection, number)
    if message and _is_reader(message, agent):
        first = execute(
            connection, "UPDATE messages SET opened_at = %s WHERE id = %s AND opened_at IS NULL", now(), number
        )
        if first:
            events.record(
                connection, message["contact_id"], "mail_opened", "opened", str(number), message_id=number
            )


def attribute(connection: Connection, settings: Settings) -> int:
    """Assigns new orders to the last mail that was clicked before them."""
    days = settings.tracking.attribution_days
    assigned = 0
    found = rows(
        connection,
        "SELECT id, contact_id, placed_at FROM orders WHERE attribution_checked = 0 AND paid = 1"
        " AND contact_id IS NOT NULL ORDER BY placed_at LIMIT 1000",
    )
    for order in found:
        click = row(
            connection,
            "SELECT message_id FROM events WHERE contact_id = %s AND type = 'mail_clicked' AND message_id IS NOT NULL"
            " AND happened_at <= %s AND happened_at > %s - INTERVAL %s DAY ORDER BY happened_at DESC, id DESC LIMIT 1",
            order["contact_id"],
            order["placed_at"],
            order["placed_at"],
            days,
        )
        execute(
            connection,
            "UPDATE orders SET attribution_checked = 1, message_id = %s WHERE id = %s",
            click["message_id"] if click else None,
            order["id"],
        )
        assigned += bool(click)
    connection.commit()
    return assigned
