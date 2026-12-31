import unittest

from email_marketing import connectors
from email_marketing.connectors.sample import START, Sample


class SampleTest(unittest.TestCase):
    def test_same_data_every_time(self):
        for kind in ("products", "customers", "orders", "checkouts", "events"):
            first, second = (list(getattr(Sample(30), kind)(None)) for _ in range(2))
            self.assertTrue(first)
            self.assertEqual(first, second)

    def test_only_invented_addresses(self):
        emails = [customer.email for customer in Sample(200).customers(None)]
        self.assertEqual(len(set(emails)), 200)
        self.assertTrue(all(email.endswith("@example.com") for email in emails))

    def test_since(self):
        later = START.replace(month=2)
        self.assertLess(len(list(Sample(200).customers(later))), 200)

    def test_create(self):
        self.assertEqual(connectors.create("sample", {"customers": 3}).number, 3)
        for kind, options in (("unknown", {}), ("sample", {"size": 1}), ("sample", {"customers": "3"})):
            with self.subTest(kind), self.assertRaises(connectors.ConnectorError):
                connectors.create(kind, options)
