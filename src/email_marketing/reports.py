"""Numbers about campaigns, flows and the whole tool."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from pymysql.connections import Connection

from email_marketing.database import now, row, rows

_NUMBERS = (
    "COUNT(m.sent_at) AS sent, COUNT(m.clicked_at) AS clicks, COUNT(m.opened_at) AS opens,"
    " COUNT(m.unsubscribed_at) AS unsubscribed, COUNT(m.bounced_at) AS bounces,"
    " COUNT(m.complained_at) AS complaints, COALESCE(SUM(m.state = 'queued'), 0) AS waiting,"
    " COALESCE(SUM(m.state = 'failed'), 0) AS failed, COALESCE(SUM(m.state = 'skipped'), 0) AS skipped"
)
_COUNTS = "o.paid = 1 AND o.cancelled_at IS NULL"


def _revenue(connection: Connection, condition: str, *values: Any) -> tuple[int, dict[str, Decimal]]:
    """Orders and revenue per currency, without what was paid back."""
    found = rows(
        connection,
        "SELECT o.currency, COUNT(*) AS orders, SUM(o.total - o.refunded) AS revenue FROM orders o"
        f" JOIN messages m ON m.id = o.message_id WHERE {_COUNTS} AND {condition} GROUP BY o.currency",
        *values,
    )
    return sum(entry["orders"] for entry in found), {entry["currency"]: entry["revenue"] for entry in found}


def _with_rates(numbers: dict[str, Any]) -> dict[str, Any]:
    result = {name: int(value or 0) for name, value in numbers.items()}
    for name in ("clicks", "opens", "unsubscribed", "bounces", "complaints"):
        result[f"{name}_rate"] = result[name] / result["sent"] if result["sent"] else 0.0
    return result


def messages(connection: Connection, condition: str, *values: Any) -> dict[str, Any]:
    """All numbers for the mails that fulfil a condition. The condition comes from the code, never from a user."""
    result = _with_rates(row(connection, f"SELECT {_NUMBERS} FROM messages m WHERE {condition}", *values))
    result["orders"], result["revenue"] = _revenue(connection, condition, *values)
    return result


def campaign(connection: Connection, campaign_id: int) -> dict[str, Any]:
    result = {"total": messages(connection, "m.campaign_id = %s", campaign_id), "variants": {}, "links": []}
    for variant in ("a", "b"):
        numbers = messages(connection, "m.campaign_id = %s AND m.variant = %s", campaign_id, variant)
        if numbers["sent"] or numbers["waiting"]:
            result["variants"][variant] = numbers
    result["links"] = links(connection, "m.campaign_id = %s", campaign_id)
    result["reasons"] = rows(
        connection,
        "SELECT detail, COUNT(*) AS number FROM messages WHERE campaign_id = %s AND state IN ('failed', 'skipped')"
        " GROUP BY detail ORDER BY number DESC LIMIT 10",
        campaign_id,
    )
    return result


def links(connection: Connection, condition: str, *values: Any) -> list[dict[str, Any]]:
    return rows(
        connection,
        "SELECT JSON_UNQUOTE(JSON_EXTRACT(e.properties, '$.url')) AS url, COUNT(*) AS clicks,"
        " COUNT(DISTINCT e.contact_id) AS people FROM events e JOIN messages m ON m.id = e.message_id"
        f" WHERE e.type = 'mail_clicked' AND {condition} GROUP BY url ORDER BY people DESC, clicks DESC LIMIT 20",
        *values,
    )


def flow(connection: Connection, flow_id: int) -> dict[str, Any]:
    states = rows(
        connection, "SELECT state, COUNT(*) AS number FROM flow_runs WHERE flow_id = %s GROUP BY state", flow_id
    )
    steps = rows(connection, "SELECT DISTINCT step_id FROM messages WHERE flow_id = %s", flow_id)
    return {
        "runs": {entry["state"]: entry["number"] for entry in states},
        "total": messages(connection, "m.flow_id = %s", flow_id),
        "steps": {
            entry["step_id"]: messages(connection, "m.flow_id = %s AND m.step_id = %s", flow_id, entry["step_id"])
            for entry in steps
        },
    }


def overview(connection: Connection, days: int = 30) -> dict[str, Any]:
    since = (now() - timedelta(days=days - 1)).replace(hour=0, minute=0, second=0)
    marketing = "m.kind IN ('campaign', 'flow') AND m.sent_at >= %s"
    shop = rows(
        connection,
        f"SELECT o.currency, SUM(o.total - o.refunded) AS revenue FROM orders o WHERE {_COUNTS}"
        " AND o.placed_at >= %s GROUP BY o.currency",
        since,
    )
    sent = rows(
        connection,
        "SELECT DATE(m.sent_at) AS day, COUNT(*) AS sent, COUNT(m.clicked_at) AS clicks FROM messages m"
        f" WHERE {marketing} GROUP BY day",
        since,
    )
    known = {entry["day"]: entry for entry in sent}
    calendar = [(since + timedelta(days=number)).date() for number in range(days)]
    growth = row(
        connection,
        "SELECT COALESCE(SUM(state = 'subscribed'), 0) AS subscribed, COALESCE(SUM(state = 'unsubscribed'), 0)"
        " AS unsubscribed FROM consent_log WHERE happened_at >= %s",
        since,
    )
    return {
        "campaigns": messages(connection, f"m.kind = 'campaign' AND {marketing}", since),
        "flows": messages(connection, f"m.kind = 'flow' AND {marketing}", since),
        "total": messages(connection, marketing, since),
        "shop_revenue": {entry["currency"]: entry["revenue"] for entry in shop},
        "growth": {name: int(value) for name, value in growth.items()},
        "days": [
            {"day": day, "sent": known.get(day, {}).get("sent", 0), "clicks": known.get(day, {}).get("clicks", 0)}
            for day in calendar
        ],
    }


def archive(connection: Connection, campaign: dict[str, Any]) -> dict[str, int]:
    """How many people received, opened and clicked an imported campaign, as far as its history was imported."""
    if campaign["started_at"] is None:
        return dict.fromkeys(("received", "opened", "clicked"), 0)
    found = rows(
        connection,
        "SELECT type, COUNT(DISTINCT contact_id) AS people FROM events"
        " WHERE type IN ('mail_received', 'mail_opened', 'mail_clicked') AND source = %s"
        " AND happened_at BETWEEN %s AND %s"
        " AND JSON_UNQUOTE(JSON_EXTRACT(properties, '$.\"Campaign Name\"')) = %s GROUP BY type",
        campaign["source"],
        campaign["started_at"] - timedelta(days=1),
        campaign["started_at"] + timedelta(days=90),
        campaign["name"],
    )
    people = {entry["type"][5:]: entry["people"] for entry in found}
    return {name: people.get(name, 0) for name in ("received", "opened", "clicked")}
