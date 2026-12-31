"""Test case with an empty database. Skipped when no test database is configured."""

import os
import unittest

from email_marketing import database
from email_marketing.settings import Database

NAME = os.environ.get("TEST_DATABASE_NAME", "")
SETTINGS = Database(
    name=NAME,
    user=os.environ.get("TEST_DATABASE_USER", "root"),
    host=os.environ.get("TEST_DATABASE_HOST", "127.0.0.1"),
    port=int(os.environ.get("TEST_DATABASE_PORT", "3306")),
)


def connect():
    return database.connect(SETTINGS, os.environ.get("TEST_DATABASE_PASSWORD", ""))


def empty(connection):
    """Drops all tables. The name has to end in _test, so that no real database is ever emptied."""
    if not NAME.endswith("_test"):
        raise RuntimeError("TEST_DATABASE_NAME has to end in _test")
    with connection.cursor() as cursor:
        cursor.execute("SELECT table_name AS name FROM information_schema.tables WHERE table_schema = DATABASE()")
        names = [row["name"] for row in cursor.fetchall()]
        cursor.execute("SET foreign_key_checks = 0")
        for name in names:
            cursor.execute(f"DROP TABLE `{name}`")
        cursor.execute("SET foreign_key_checks = 1")
    connection.commit()


@unittest.skipUnless(NAME, "TEST_DATABASE_NAME is not set")
class DatabaseTest(unittest.TestCase):
    migrated = True

    def setUp(self):
        self.connection = connect()
        self.addCleanup(self.connection.close)
        empty(self.connection)
        if self.migrated:
            database.migrate(self.connection)

    def rows(self, sql, *values):
        with self.connection.cursor() as cursor:
            cursor.execute(sql, values)
            return list(cursor.fetchall())
