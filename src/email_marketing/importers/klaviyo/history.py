"""Events: what happened in the past. They never start a flow."""

from __future__ import annotations

import re
from datetime import timedelta
from typing import Any

from email_marketing import events
from email_marketing.database import execute, row, to_utc
from email_marketing.importers.klaviyo.base import SHOP_METRICS, SOURCE, Job, event_name, moment, plain_name

_PRIVATE = re.compile(r"(^|[ _$])ip($|[ _])|address|phone|token|passw|session", re.I)
# An event can arrive late, with an earlier time. Reading a day twice changes nothing.
OVERLAP = timedelta(days=1)


def import_events(job: Job) -> None:
    metrics, people = job.metrics, job.contacts()
    # Orders and checkouts come from the shop itself, under the names of this tool. The entries of
    # Klaviyo get other names, otherwise every order would count twice.
    names = {number: plain_name(name) if name in SHOP_METRICS else event_name(name) for number, name in metrics.items()}
    if any(name in SHOP_METRICS for name in metrics.values()):
        job.report.remark(
            "events",
            "Orders and checkouts of the old tool are saved as placed_order and checkout_started_imported. Segments"
            " and flows use the data of the shop, so run a full synchronisation of the shop as well.",
        )
    parameters: dict[str, Any] = {"include": "metric", "page[size]": 1000, "sort": "datetime"}
    if job.dry_run:
        # Reading everything only to throw it away takes too long
        page = job.client.get("/api/events", {**parameters, "sort": "-datetime"})
        _save(job, page, names, people)
        job.report.remark("events", "Only the latest 1000 events were tried, because this was a dry run.")
        return
    state = row(job.connection, "SELECT synced_until FROM sync_state WHERE source = %s AND kind = 'events'", SOURCE)
    if state:
        parameters["filter"] = f"greater-or-equal(datetime,{state['synced_until'] - OVERLAP:%Y-%m-%dT%H:%M:%SZ})"
    for page in job.client.pages("/api/events", parameters):
        latest = _save(job, page, names, people)
        if latest:
            # Together with the events, so that an interrupted import goes on from here
            execute(
                job.connection,
                "INSERT INTO sync_state (source, kind, synced_until) VALUES (%s, 'events', %s)"
                " ON DUPLICATE KEY UPDATE synced_until = GREATEST(synced_until, VALUES(synced_until))",
                SOURCE,
                latest,
            )
        job.commit()


def _save(job: Job, page: dict[str, Any], names: dict[str, str], people: dict[str, int]) -> Any:
    latest = None
    for event in page["data"]:
        details, relations = event["attributes"], event.get("relationships") or {}
        happened_at = moment(details.get("datetime"))
        if happened_at is None:
            job.report.count("events", "left out: no time")
            continue
        latest = max(latest or to_utc(happened_at), to_utc(happened_at))
        contact = people.get(((relations.get("profile") or {}).get("data") or {}).get("id"))
        name = names.get(((relations.get("metric") or {}).get("data") or {}).get("id"))
        if contact is None:
            job.report.count("events", "left out: contact was not imported")
        elif not name:
            job.report.count("events", "left out: unknown metric")
        elif events.record(
            job.connection,
            contact,
            name,
            SOURCE,
            event["id"],
            happened_at,
            clean(details.get("event_properties") or {}),
            imported=True,
        ):
            job.report.count("events", name)
        else:
            job.report.count("events", "known already")
    return latest


def clean(properties: dict[str, Any]) -> dict[str, Any]:
    """Keeps simple values. Whole orders, addresses and IP addresses stay behind."""
    result = {}
    for name, value in properties.items():
        if _PRIVATE.search(name) or not 0 < len(name) <= 200 or len(result) == 60:
            continue
        if isinstance(value, str):
            value = value[:500]
        elif isinstance(value, list):
            value = [str(entry)[:200] for entry in value if isinstance(entry, (str, int, float))][:50]
        elif not isinstance(value, (int, float)):
            continue
        if value not in ("", []):
            result[name] = value
    return result
