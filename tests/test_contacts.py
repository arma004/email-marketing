import hashlib
import unittest
from datetime import datetime, timedelta, timezone

from db import DatabaseTest

from email_marketing import contacts
from email_marketing.contacts import PENDING, SUBSCRIBED, UNSUBSCRIBED

MONDAY = datetime(2026, 6, 1, 8, tzinfo=timezone.utc)
TUESDAY = MONDAY + timedelta(days=1)


class AddressTest(unittest.TestCase):
    def test_one_spelling(self):
        self.assertEqual(contacts.normalize("  Ada@Example.COM "), "ada@example.com")
        self.assertEqual(contacts.email_hash("Ada@example.com"), hashlib.sha256(b"ada@example.com").hexdigest())
        for wrong in ("", "ada", "ada@example", "a@b@example.com", "a b@example.com", "a@example.com\nBcc: x"):
            with self.subTest(wrong), self.assertRaises(ValueError):
                contacts.normalize(wrong)


class ContactTest(DatabaseTest):
    def setUp(self):
        super().setUp()
        self.ada = contacts.save(self.connection, "ada@example.com", first_name="Ada")

    def consent(self, state, moment, source="shop", **more):
        return contacts.record_consent(self.connection, self.ada, state, source, moment, **more)

    def contact(self):
        return self.rows("SELECT * FROM contacts WHERE id = %s", self.ada)[0]

    def mailable(self, double=False):
        return contacts.may_receive_marketing(self.connection, self.ada, double)

    def test_exists_once(self):
        self.assertEqual(contacts.save(self.connection, "ADA@example.com", first_name="", country="DE"), self.ada)
        self.assertEqual((self.contact()["first_name"], self.contact()["country"]), ("Ada", "DE"))
        self.assertEqual(self.rows("SELECT COUNT(*) AS n FROM contacts")[0]["n"], 1)

    def test_accents_are_different_people(self):
        self.assertNotEqual(contacts.save(self.connection, "adá@example.com"), self.ada)

    def test_properties_are_merged(self):
        contacts.save(self.connection, "ada@example.com", {"size": "M", "vip": True})
        contacts.save(self.connection, "ada@example.com", {"size": "L"})
        self.assertEqual(contacts.json.loads(self.contact()["properties"]), {"size": "L", "vip": True})

    def test_nobody_is_mailed_without_consent(self):
        self.assertFalse(self.mailable())
        self.consent(PENDING, MONDAY)
        self.assertFalse(self.mailable())

    def test_confirmation(self):
        self.consent(SUBSCRIBED, MONDAY)
        self.assertTrue(self.mailable())
        self.assertFalse(self.mailable(double=True))
        self.consent(SUBSCRIBED, TUESDAY, "form", double_opt_in=True)
        self.assertTrue(self.mailable(double=True))
        self.consent(SUBSCRIBED, TUESDAY + timedelta(days=1))
        self.assertTrue(self.mailable(double=True))

    def test_new_signup_after_withdrawal_needs_a_new_confirmation(self):
        self.consent(SUBSCRIBED, MONDAY, double_opt_in=True)
        self.consent(UNSUBSCRIBED, TUESDAY)
        self.consent(SUBSCRIBED, TUESDAY + timedelta(days=1))
        self.assertTrue(self.mailable())
        self.assertFalse(self.mailable(double=True))

    def test_latest_change_wins_in_any_order(self):
        self.assertTrue(self.consent(UNSUBSCRIBED, TUESDAY))
        self.assertFalse(self.consent(SUBSCRIBED, MONDAY))
        self.assertFalse(self.mailable())
        self.assertEqual(len(self.rows("SELECT * FROM consent_log")), 2)

    def test_withdrawal_wins_at_the_same_time(self):
        for first, second in ((SUBSCRIBED, UNSUBSCRIBED), (UNSUBSCRIBED, SUBSCRIBED)):
            self.consent(first, MONDAY, first)
            self.consent(second, MONDAY, second)
            self.assertFalse(self.mailable())

    def test_repeated_reports_are_logged_once(self):
        self.assertTrue(self.consent(SUBSCRIBED, MONDAY))
        self.assertFalse(self.consent(SUBSCRIBED, MONDAY))
        self.assertEqual(len(self.rows("SELECT * FROM consent_log")), 1)

    def test_pending_does_not_end_a_subscription(self):
        self.consent(SUBSCRIBED, MONDAY)
        self.consent(PENDING, TUESDAY)
        self.assertTrue(self.mailable())

    def test_unknown_time(self):
        self.consent(SUBSCRIBED, None)
        self.assertTrue(self.mailable())
        self.consent(UNSUBSCRIBED, MONDAY, "import")
        self.assertFalse(self.mailable())
        self.consent(SUBSCRIBED, None, "other")
        self.assertFalse(self.mailable())

    def test_withdrawal_without_time_counts_once(self):
        self.consent(SUBSCRIBED, MONDAY)
        self.assertTrue(self.consent(UNSUBSCRIBED, None))
        self.assertFalse(self.mailable())
        self.assertFalse(self.consent(SUBSCRIBED, TUESDAY))
        self.assertFalse(self.mailable())
        later = datetime.now(timezone.utc)
        self.connection.cursor().execute("UPDATE contacts SET consent_at = %s", (TUESDAY.replace(tzinfo=None),))
        self.consent(SUBSCRIBED, later, "form")
        self.assertFalse(self.consent(UNSUBSCRIBED, None))
        self.assertTrue(self.mailable())

    def test_future_times_are_not_believed(self):
        self.consent(SUBSCRIBED, datetime(2090, 1, 1, tzinfo=timezone.utc))
        self.assertLess(self.contact()["consent_at"], datetime(2089, 1, 1))

    def test_suppression_survives_deletion_and_new_import(self):
        contacts.suppress(self.connection, "Ada@Example.com", "complaint")
        self.consent(SUBSCRIBED, MONDAY, double_opt_in=True)
        self.assertFalse(self.mailable())
        self.connection.cursor().execute("DELETE FROM contacts")
        self.ada = contacts.save(self.connection, "ada@example.com")
        self.consent(SUBSCRIBED, TUESDAY, double_opt_in=True)
        self.assertFalse(self.mailable())
        self.assertTrue(contacts.is_suppressed(self.connection, "ada@example.com"))
        self.assertNotIn("ada", str(self.rows("SELECT * FROM suppressions")))

    def test_counts(self):
        self.consent(SUBSCRIBED, MONDAY)
        contacts.save(self.connection, "bob@example.com")
        contacts.suppress(self.connection, "eve@example.com", "manual")
        self.assertEqual(
            contacts.counts(self.connection, False),
            {"contacts": 2, "subscribed": 1, "confirmed": 0, "unsubscribed": 0, "mailable": 1, "suppressed": 1},
        )
        self.assertEqual(contacts.counts(self.connection, True)["mailable"], 0)
