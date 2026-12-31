"""The part that runs all the time: reads the shop, starts flows and sends what is due."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from contextlib import closing
from datetime import datetime, timedelta
from typing import Any

import pymysql
from pymysql.connections import Connection

from email_marketing import campaigns, database, flows, privacy, queue, signup, sync, tracking, transport
from email_marketing.connectors import Connector
from email_marketing.database import execute, from_json, now, row, to_json
from email_marketing.settings import Settings

PAUSE = 10
log = logging.getLogger(__name__)


def remember(connection: Connection, name: str, value: Any) -> None:
    execute(
        connection,
        "INSERT INTO state (name, value) VALUES (%s, %s)"
        " ON DUPLICATE KEY UPDATE value = VALUES(value), updated_at = UTC_TIMESTAMP()",
        name,
        to_json(value),
    )


def recall(connection: Connection, name: str) -> dict[str, Any] | None:
    found = row(connection, "SELECT value, updated_at FROM state WHERE name = %s", name)
    return {"value": from_json(found["value"]), "at": found["updated_at"]} if found else None


def ask_for_sync(connection: Connection) -> None:
    """Called when the shop reports a change. The next round reads it."""
    remember(connection, "sync_wanted", True)


class Worker:
    def __init__(self, settings: Settings, connector: Connector, sender: Any = None) -> None:
        self.settings, self.connector = settings, connector
        self.sender = sender or transport.create(settings)
        self.synced: datetime | None = None
        self.cleaned: datetime | None = None

    def round(self, connection: Connection) -> list[str]:
        """Does everything that is due once. A problem in one part does not stop the others."""
        problems = []
        jobs: tuple[tuple[str, Callable[[Connection], Any]], ...] = (
            ("sync", self._sync),
            ("campaigns", lambda db: campaigns.work(db, self.settings)),
            ("flows", self._flows),
            ("sending", self._send),
            ("revenue", lambda db: tracking.attribute(db, self.settings)),
            ("consent", self._write_consent),
            ("clean up", self._clean_up),
        )
        for name, job in jobs:
            try:
                job(connection)
                connection.commit()
            except (pymysql.err.OperationalError, pymysql.err.InterfaceError) as error:
                if not connection.open or error.args[0] in (0, 2006, 2013, 2014):
                    raise
                connection.rollback()
                problems.append(f"{name}: {type(error).__name__} {error.args[0]}")
                log.exception("Problem in: %s", name)
            except Exception as error:
                connection.rollback()
                problems.append(f"{name}: {type(error).__name__}: {error}"[:300])
                log.exception("Problem in: %s", name)
        remember(connection, "worker", {"problems": problems})
        connection.commit()
        return problems

    def _sync(self, connection: Connection) -> None:
        wanted = recall(connection, "sync_wanted")
        every = timedelta(minutes=self.settings.sync.every_minutes)
        if not wanted and self.synced and now() - self.synced < every:
            return
        # Also after a failure, so that a broken shop is not asked every few seconds
        self.synced = now()
        execute(connection, "DELETE FROM state WHERE name = 'sync_wanted'")
        connection.commit()
        try:
            result = sync.run(connection, self.settings.connector.type, self.connector)
        except Exception as error:
            connection.rollback()
            remember(connection, "sync", {"error": f"{type(error).__name__}: {error}"[:300]})
            raise
        remember(connection, "sync", {"saved": {kind: saved for kind, (saved, _) in result.items()}})

    def _flows(self, connection: Connection) -> None:
        flows.start_runs(connection, self.settings)
        flows.advance(connection, self.settings)

    def _send(self, connection: Connection) -> None:
        result = queue.run(connection, self.settings, self.sender)
        if result.sent or result.failed or result.unclear:
            log.info("%s sent, %s failed, %s unclear", result.sent, result.failed, result.unclear)
        if result.stopped.startswith("provider"):
            raise RuntimeError(result.stopped)

    def _write_consent(self, connection: Connection) -> None:
        if self.settings.sync.write_consent:
            signup.write_back(connection, self.settings.connector.type, self.connector)

    def _clean_up(self, connection: Connection) -> None:
        if self.cleaned is None or now() - self.cleaned > timedelta(days=1):
            self.cleaned = now()
            privacy.clean_up(connection, self.settings)


def run(
    settings: Settings, password: str, connector: Connector, stop: threading.Event, once: bool = False
) -> list[str]:
    """Works until stop is set. The lock makes sure that never two workers send at the same time."""
    worker = Worker(settings, connector)
    problems: list[str] = []
    while not stop.is_set():
        try:
            with closing(database.connect(settings.database, password)) as connection:
                with database.lock(connection, "worker"):
                    interrupted = queue.recover(connection)
                    if interrupted:
                        log.warning("%s mail(s) were interrupted and are not sent again", interrupted)
                    while not stop.is_set():
                        problems = worker.round(connection)
                        if once:
                            return problems
                        stop.wait(PAUSE)
        except (pymysql.err.MySQLError, database.DatabaseError) as error:
            if once:
                raise
            log.error("Database not available, next try in a minute (%s)", type(error).__name__)
            stop.wait(60)
    return problems
