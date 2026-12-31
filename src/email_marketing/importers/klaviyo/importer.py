"""Runs the parts of the import in the right order."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from pymysql.connections import Connection

from email_marketing import database
from email_marketing.importers.klaviyo.api import Client
from email_marketing.importers.klaviyo.automation import import_flows, import_segments
from email_marketing.importers.klaviyo.base import Job, Report
from email_marketing.importers.klaviyo.content import Mails, import_campaigns
from email_marketing.importers.klaviyo.history import import_events
from email_marketing.importers.klaviyo.people import import_lists, import_people
from email_marketing.settings import Settings

# Later parts refer to earlier ones, for example a flow to a list
_STEPS: dict[str, Callable[[Job, Mails], None]] = {
    "people": lambda job, content: import_people(job),
    "lists": lambda job, content: import_lists(job),
    "segments": lambda job, content: import_segments(job),
    "mails": lambda job, content: content.library(),
    "flows": import_flows,
    "campaigns": import_campaigns,
    "events": lambda job, content: import_events(job),
}
PARTS = tuple(_STEPS)


def run(
    connection: Connection,
    settings: Settings,
    client: Client,
    parts: Iterable[str] = PARTS,
    dry_run: bool = False,
    tell: Callable[[str], None] = lambda text: None,
) -> Report:
    """Repeating an import is safe: people and events are updated, everything that can be edited here stays."""
    wanted = set(parts)
    job = Job(connection, settings, client, Report(), dry_run)
    content = Mails(job)
    with database.lock(connection, "klaviyo"):
        try:
            for name, step in _STEPS.items():
                if name in wanted:
                    tell(name)
                    step(job, content)
                    job.commit()
        finally:
            # Also takes back an unfinished part after an error
            connection.rollback()
    return job.report
