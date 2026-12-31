"""Test case with an empty database. Skipped when no test database is configured."""

import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from email_marketing import contacts, database, mails, queue
from email_marketing.settings import Database, parse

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


CONFIG = {
    "shop": {
        "name": "Example Shop",
        "url": "https://shop.example.com",
        "timezone": "Europe/Berlin",
        "default_language": "en",
        "languages": ["en", "de"],
    },
    "sender": {
        "name": "Example Shop",
        "address": "news@shop.example.com",
        "reply_to": "news@shop.example.com",
        "postal_address": "Example Street 1",
    },
    "database": {"name": NAME or "x", "user": "x"},
    "connector": {"type": "sample"},
    "sending": {"test_mode": False, "window_start": "00:00", "window_end": "23:59", "max_per_contact_and_week": 100},
}


def settings(**changes):
    """Settings for tests, for example settings(sending={"test_mode": True})."""
    names = {**CONFIG, **{name: {**CONFIG.get(name, {}), **values} for name, values in changes.items()}}
    return parse(names)


class Outbox:
    """Stands in for the delivery provider. fail is a list of exceptions for the next mails."""

    def __init__(self):
        self.mails, self.fail = [], []

    def send(self, envelope):
        if self.fail:
            error = self.fail.pop(0)
            if error:
                raise error
        self.mails.append(envelope)
        return f"id-{len(self.mails)}"

    def html(self, number=-1):
        return self.mails[number].message.get_body(("html",)).get_content()


CONTENT = {"en": {"subject": "Hi {{ first_name | default('you') }}", "blocks": [{"type": "text", "text": "Hello"}]}}


class ToolTest(DatabaseTest):
    """A database with a few helpers, a mailbox and a secret."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ, {"EMAIL_MARKETING_SECRET_KEY": "x" * 40})
        patch.start()
        self.addCleanup(patch.stop)
        self.settings = settings()
        self.outbox = Outbox()

    def contact(self, name="ada", state="subscribed", double=True, **details):
        number = contacts.save(self.connection, f"{name}@example.com", **details)
        if state:
            moment = datetime.now(timezone.utc) - timedelta(days=30)
            contacts.record_consent(self.connection, number, state, "test", moment, double)
        self.connection.commit()
        return number

    def mail(self, content=None, name="Mail"):
        return mails.create(self.connection, name, content or CONTENT)

    def send(self, **options):
        result = queue.run(self.connection, options.pop("settings", self.settings), self.outbox)
        return result

    def order(self, contact_id, total="20.00", days=0, number=None, **values):
        self.numbers = getattr(self, "numbers", 0) + 1
        return database.insert(
            self.connection,
            "orders",
            source="test",
            external_id=str(self.numbers),
            contact_id=contact_id,
            number=number or f"#{self.numbers}",
            placed_at=database.now() - timedelta(days=days),
            total=total,
            currency="EUR",
            **{"paid": 1, **values},
        )

    def one(self, sql, *values):
        return next(iter(self.rows(sql, *values)[0].values()))
