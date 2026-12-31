"""What all parts of the import share."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from pymysql.connections import Connection

from email_marketing.database import row, rows
from email_marketing.events import KNOWN
from email_marketing.importers.klaviyo.api import Client
from email_marketing.settings import Settings

SOURCE = "klaviyo"

# Metrics of Klaviyo that this tool knows under its own name
MAIL_METRICS = {"Received Email": "received", "Opened Email": "opened", "Clicked Email": "clicked"}
SHOP_METRICS = {
    "Placed Order": "order_placed",
    "Checkout Started": "checkout_started",
    "Started Checkout": "checkout_started",
    "Refunded Order": "order_refunded",
}
SIGNUP_METRICS = {"Subscribed to List", "Subscribed to Email Marketing"}


def event_name(metric: str) -> str:
    """The name that this tool uses for a metric of Klaviyo. Viewed Product becomes viewed_product."""
    if metric in SIGNUP_METRICS:
        return "signup_confirmed"
    if metric in MAIL_METRICS:
        return f"mail_{MAIL_METRICS[metric]}"
    return SHOP_METRICS.get(metric) or plain_name(metric)


def plain_name(metric: str) -> str:
    """A name that other programs can report as well, see docs/api.md."""
    name = re.sub(r"[^a-z0-9]+", "_", metric.lower()).strip("_")[:50]
    return f"{name}_imported" if name in KNOWN or not name else name


@dataclass
class Report:
    """What was imported, and what a person has to look at. Contains no personal data."""

    numbers: dict[str, Counter[str]] = field(default_factory=lambda: defaultdict(Counter))
    remarks: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))

    def count(self, part: str, what: str, number: int = 1) -> None:
        self.numbers[part][what] += number

    def remark(self, part: str, text: str) -> None:
        if text not in self.remarks[part]:
            self.remarks[part].append(text)

    def lines(self) -> list[str]:
        result = []
        for part in dict.fromkeys([*self.numbers, *self.remarks]):
            result.append(f"\n{part.capitalize()}")
            result += [f"  {number:>9}  {what}" for what, number in self.numbers.get(part, {}).items()]
            result += [f"  !! {text}" for text in self.remarks.get(part, [])]
        return result


@dataclass
class Job:
    connection: Connection
    settings: Settings
    client: Client
    report: Report
    dry_run: bool = False
    _metrics: dict[str, str] | None = None
    _groups: dict[str, dict[str, int]] = field(default_factory=dict)

    def commit(self) -> None:
        # A dry run does everything, and takes it back at the end
        if not self.dry_run:
            self.connection.commit()

    @property
    def metrics(self) -> dict[str, str]:
        """The names of the metrics by their ids."""
        if self._metrics is None:
            self._metrics = {
                entry["id"]: str(entry["attributes"].get("name") or "") for entry in self.client.all("/api/metrics")
            }
        return self._metrics

    def known(self, table: str) -> dict[str, int]:
        """The ids here of everything in this table that came from Klaviyo."""
        if table not in self._groups:
            found = rows(self.connection, f"SELECT id, external_id FROM {table} WHERE source = %s", SOURCE)
            self._groups[table] = {entry["external_id"]: entry["id"] for entry in found}
        return self._groups[table]

    def contacts(self) -> dict[str, int]:
        found = rows(self.connection, "SELECT external_id, contact_id FROM contact_sources WHERE source = %s", SOURCE)
        return {entry["external_id"]: entry["contact_id"] for entry in found}

    def value(self, sql: str, *values: Any) -> int:
        return int(next(iter(row(self.connection, sql, *values).values())) or 0)


def moment(text: Any) -> datetime | None:
    """A time from Klaviyo. Without a time zone it means UTC."""
    if not text:
        return None
    try:
        result = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return result if result.tzinfo else result.replace(tzinfo=timezone.utc)
