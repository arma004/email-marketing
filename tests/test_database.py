import unittest
from datetime import datetime, timedelta, timezone

from db import DatabaseTest, connect

from email_marketing import database


class HelperTest(unittest.TestCase):
    def test_times_become_utc(self):
        moment = datetime(2026, 7, 1, 12, 0, 0, 5, tzinfo=timezone(timedelta(hours=2)))
        self.assertEqual(database.to_utc(moment), datetime(2026, 7, 1, 10))
        with self.assertRaises(ValueError):
            database.to_utc(datetime(2026, 7, 1))

    def test_statements(self):
        self.assertEqual(database._statements("-- a; b\nSELECT 1;\n\nSELECT 2;\n"), ["SELECT 1", "SELECT 2"])


class MigrationTest(DatabaseTest):
    migrated = False

    def test_empty_database(self):
        self.assertEqual(database.pending(self.connection), ["001_base.sql", "002_marketing.sql"])
        self.assertEqual(database.migrate(self.connection), ["001_base.sql", "002_marketing.sql"])
        self.assertEqual(database.pending(self.connection), [])
        self.assertEqual(database.migrate(self.connection), [])

    def test_continues_after_an_interruption(self):
        first = database._statements(database._migrations()[1][1])[0]
        with self.connection.cursor() as cursor:
            cursor.execute(first)
        self.assertEqual(database.migrate(self.connection), ["001_base.sql", "002_marketing.sql"])

    def test_only_one_at_a_time(self):
        other = connect()
        self.addCleanup(other.close)
        with other.cursor() as cursor:
            cursor.execute("SELECT GET_LOCK(CONCAT(DATABASE(), '.migrate'), 0)")
        with self.assertRaisesRegex(database.DatabaseError, "Already running"):
            database.migrate(self.connection)
