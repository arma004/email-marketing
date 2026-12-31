from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from db import DatabaseTest

from email_marketing import contacts, sync
from email_marketing.connectors import Connector, Consent, Customer, Item, Order
from email_marketing.connectors.sample import Sample

MONDAY = datetime(2026, 6, 1, 8, tzinfo=timezone.utc)
TABLES = ("contacts", "contact_sources", "consent_log", "products", "orders", "order_items", "checkouts", "events")


class FakeShop(Connector):
    def __init__(self, customers=(), orders=()):
        self.data = {"customers": customers, "orders": orders}
        self.since = []

    def customers(self, since):
        self.since.append(since)
        yield from self.data["customers"]

    def orders(self, since):
        for order in self.data["orders"]:
            if isinstance(order, Exception):
                raise order
            yield order


class SyncTest(DatabaseTest):
    def sync(self, shop, **more):
        return sync.run(self.connection, "shop", shop, **more)

    def snapshot(self):
        return {name: self.rows(f"SELECT COUNT(*) AS n FROM {name}")[0]["n"] for name in TABLES}

    def test_twice_is_the_same_as_once(self):
        self.sync(Sample(60))
        before = self.snapshot()
        self.assertTrue(all(before.values()), before)
        self.assertEqual(before["contacts"], 60)
        self.sync(Sample(60), full=True)
        self.assertEqual(self.snapshot(), before)

    def test_only_changes_are_read_later(self):
        shop = FakeShop()
        self.sync(shop)
        self.sync(shop)
        self.sync(shop, full=True)
        first, second, full = shop.since
        self.assertIsNone(first)
        self.assertAlmostEqual(
            second, datetime.now(timezone.utc) - sync.OVERLAP, delta=timedelta(minutes=1)
        )
        self.assertIsNone(full)

    def test_an_order_is_not_a_consent(self):
        order = Order("1", "#1", "Ada@example.com", MONDAY, True, Decimal("5"), "EUR")
        self.sync(FakeShop(orders=[order]))
        self.assertEqual(contacts.counts(self.connection, False)["mailable"], 0)

    def test_changed_order_replaces_the_old_one(self):
        items = [Item("Tea", 1, Decimal("5")), Item("Mug", 1, Decimal("9"))]
        order = Order("1", "#1", "ada@example.com", MONDAY, True, Decimal("14"), "EUR", items=items)
        self.sync(FakeShop(orders=[order]))
        self.sync(FakeShop(orders=[replace(order, refunded=Decimal("9.00"), items=items[:1])]))
        self.assertEqual(self.rows("SELECT refunded FROM orders"), [{"refunded": Decimal("9.00")}])
        self.assertEqual(self.rows("SELECT title FROM order_items"), [{"title": "Tea"}])

    def test_interrupted_run_is_repeated(self):
        order = Order("1", "#1", "ada@example.com", MONDAY, True, Decimal("5"), "EUR")
        with self.assertRaises(ConnectionError):
            self.sync(FakeShop(orders=[order, ConnectionError()]))
        self.assertEqual(self.rows("SELECT * FROM orders"), [])
        self.assertEqual({row["kind"] for row in self.rows("SELECT kind FROM sync_state")}, {"products", "customers"})
        self.sync(FakeShop(orders=[order]))
        self.assertEqual(len(self.rows("SELECT * FROM orders")), 1)

    def test_missing_and_broken_addresses(self):
        people = [Customer("1", ""), Customer("2", "nobody"), Customer("3", "ada@example.com")]
        guest = Order("1", "#1", None, MONDAY, True, Decimal("5"), "EUR")
        result = self.sync(FakeShop(people, [guest]))
        self.assertEqual(result["customers"], (1, 2))
        self.assertEqual(result["orders"], (1, 0))

    def test_new_address_needs_its_own_consent(self):
        consent = Consent("subscribed", MONDAY)
        self.sync(FakeShop([Customer("1", "old@example.com", consent=consent)]))
        self.sync(FakeShop([Customer("1", "new@example.com")]))
        subscribed = self.rows("SELECT email FROM contacts WHERE consent_state = 'subscribed'")
        self.assertEqual(subscribed, [{"email": "old@example.com"}])
        linked = self.rows("SELECT email FROM contacts JOIN contact_sources ON contact_id = id")
        self.assertEqual(linked, [{"email": "new@example.com"}])

    def test_erased_people_do_not_come_back(self):
        contacts.suppress(self.connection, "ada@example.com", "deleted")
        order = Order("1", "#1", "ada@example.com", MONDAY, True, Decimal("5"), "EUR")
        self.sync(FakeShop([Customer("1", "ada@example.com", "Ada")], [order]))
        self.assertEqual(self.snapshot()["contacts"], 0)
        self.assertEqual(self.rows("SELECT contact_id FROM orders"), [{"contact_id": None}])

    def test_invalid_address_is_blocked(self):
        customer = Customer("1", "ada@example.com", consent=Consent("subscribed", MONDAY), email_valid=False)
        self.sync(FakeShop([customer]))
        self.assertEqual(contacts.counts(self.connection, False)["mailable"], 0)
