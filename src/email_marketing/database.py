"""Connection to MariaDB and the migrations of the schema. All times in the database are UTC."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from importlib import resources
from typing import Any

import pymysql
from pymysql.connections import Connection
from pymysql.cursors import DictCursor

from email_marketing.settings import Database

_FILE = re.compile(r"(\d{3})_[a-z0-9_]+\.sql")


class DatabaseError(Exception):
    """The database cannot be used as it is. The message says what to do."""


def connect(settings: Database, password: str) -> Connection:
    """Opens a connection. The caller commits, nothing is saved on its own."""
    try:
        return pymysql.connect(
            host=settings.host,
            port=settings.port,
            user=settings.user,
            password=password,
            database=settings.name,
            charset="utf8mb4",
            cursorclass=DictCursor,
            autocommit=False,
            connect_timeout=10,
            init_command="SET time_zone = '+00:00', sql_mode = 'STRICT_ALL_TABLES,NO_ENGINE_SUBSTITUTION'",
        )
    except pymysql.err.OperationalError as error:
        raise DatabaseError(f"No connection to the database: {error.args[1]}") from None


def rows(connection: Connection, sql: str, *values: Any) -> list[dict[str, Any]]:
    with connection.cursor() as cursor:
        cursor.execute(sql, values)
        return list(cursor.fetchall())


def row(connection: Connection, sql: str, *values: Any) -> dict[str, Any] | None:
    with connection.cursor() as cursor:
        cursor.execute(sql, values)
        return cursor.fetchone()


def execute(connection: Connection, sql: str, *values: Any) -> int:
    """Runs a statement and returns the number of changed rows."""
    with connection.cursor() as cursor:
        return cursor.execute(sql, values)


def insert(connection: Connection, table: str, **values: Any) -> int:
    """Adds a row and returns its id. Dictionaries and lists are stored as JSON."""
    with connection.cursor() as cursor:
        cursor.execute(
            f"INSERT INTO {table} ({', '.join(values)}) VALUES ({', '.join(['%s'] * len(values))})",
            [to_json(value) if isinstance(value, (dict, list)) else value for value in values.values()],
        )
        return cursor.lastrowid


def update(connection: Connection, table: str, number: int, **values: Any) -> int:
    with connection.cursor() as cursor:
        return cursor.execute(
            f"UPDATE {table} SET {', '.join(f'{name} = %s' for name in values)} WHERE id = %s",
            [to_json(value) if isinstance(value, (dict, list)) else value for value in values.values()] + [number],
        )


def to_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def from_json(value: str | None) -> Any:
    return json.loads(value) if value else {}


def to_utc(moment: datetime | None) -> datetime | None:
    """Turns a time with a time zone into the form that the database stores."""
    if moment is None:
        return None
    if moment.tzinfo is None:
        raise ValueError("A time needs a time zone")
    return moment.astimezone(timezone.utc).replace(tzinfo=None, microsecond=0)


def now() -> datetime:
    return to_utc(datetime.now(timezone.utc))


@contextmanager
def lock(connection: Connection, task: str) -> Iterator[None]:
    """Makes sure that a task runs only once at a time per database."""
    with connection.cursor() as cursor:
        # The database is part of the name, because MariaDB shares locks between all databases
        cursor.execute("SELECT GET_LOCK(CONCAT(DATABASE(), '.', %s), 5) AS locked", (task,))
        if cursor.fetchone()["locked"] != 1:
            raise DatabaseError(f"Already running: {task}")
        try:
            yield
        finally:
            cursor.execute("SELECT RELEASE_LOCK(CONCAT(DATABASE(), '.', %s))", (task,))


def _migrations() -> dict[int, tuple[str, str]]:
    found = {}
    for file in resources.files("email_marketing").joinpath("migrations").iterdir():
        match = _FILE.fullmatch(file.name)
        if match:
            found[int(match[1])] = (file.name, file.read_text(encoding="utf-8"))
    return dict(sorted(found.items()))


def _statements(sql: str) -> list[str]:
    """Splits a migration. Rule for the files: a semicolon only at the end of a statement."""
    lines = [line for line in sql.splitlines() if not line.lstrip().startswith("--")]
    return [part.strip() for part in "\n".join(lines).split(";") if part.strip()]


def pending(connection: Connection) -> list[str]:
    """File names of the migrations that are still missing."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT 1 FROM information_schema.tables"
            " WHERE table_schema = DATABASE() AND table_name = 'schema_migrations'"
        )
        done = set()
        if cursor.fetchone():
            cursor.execute("SELECT version FROM schema_migrations")
            done = {row["version"] for row in cursor.fetchall()}
    return [name for version, (name, _) in _migrations().items() if version not in done]


def migrate(connection: Connection) -> list[str]:
    """Brings the schema up to date and returns the names of the applied files."""
    with lock(connection, "migrate"), connection.cursor() as cursor:
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " version INT NOT NULL PRIMARY KEY, name VARCHAR(191) NOT NULL,"
            " applied_at DATETIME NOT NULL DEFAULT (UTC_TIMESTAMP())) ENGINE=InnoDB"
        )
        missing = pending(connection)
        for version, (name, sql) in _migrations().items():
            if name not in missing:
                continue
            for statement in _statements(sql):
                cursor.execute(statement)
            cursor.execute("INSERT INTO schema_migrations (version, name) VALUES (%s, %s)", (version, name))
            connection.commit()
        return missing
