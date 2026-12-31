from datetime import timedelta

from db import ToolTest

from email_marketing import contacts, events, segments
from email_marketing.database import execute, insert, now, to_utc
from email_marketing.events import aware
from email_marketing.segments import PRESETS, SegmentError


def rule(**values):
    return {"match": "all", "groups": [{"match": "any", "rules": [values]}]}


class SegmentTest(ToolTest):
    def setUp(self):
        super().setUp()
        plan = {"plan": "pro", "n": 5}
        self.ada = self.contact("ada", first_name="Ada", country="DE", language="de", properties=plan)
        self.ben = self.contact("ben", state="unsubscribed", first_name="Ben_x", properties={"n": "12", "a.b": True})
        self.eve = self.contact("eve", state=None)
        self.names = {self.ada: "a", self.ben: "b", self.eve: "e"}

    def found(self, definition):
        members = segments.members(self.connection, definition)
        return "".join(sorted(self.names[member["id"]] for member in members))

    def test_fields_and_properties(self):
        for values, expected in (
            ({"type": "field", "field": "country", "operator": "equals", "value": "DE"}, "a"),
            ({"type": "field", "field": "country", "operator": "not_equals", "value": "DE"}, "be"),
            ({"type": "field", "field": "first_name", "operator": "unknown"}, "e"),
            ({"type": "field", "field": "first_name", "operator": "contains", "value": "_"}, "b"),
            ({"type": "field", "field": "email", "operator": "in", "value": ["ada@example.com", "x"]}, "a"),
            ({"type": "property", "name": "plan", "operator": "equals", "value": "pro"}, "a"),
            ({"type": "property", "name": "plan", "operator": "unknown"}, "be"),
            ({"type": "property", "name": "n", "operator": "more", "value": 6}, "b"),
            ({"type": "property", "name": "n", "operator": "at_most", "value": 5}, "a"),
            ({"type": "property", "name": "a.b", "operator": "equals", "value": True}, "b"),
            ({"type": "property", "name": 'x" OR 1=1 --', "operator": "known"}, ""),
            ({"type": "consent", "value": "mailable"}, "a"),
            ({"type": "consent", "value": "none"}, "e"),
            ({"type": "consent", "value": "subscribed", "within_days": 10}, ""),
            ({"type": "created", "within_days": 1}, "abe"),
            ({"type": "sample", "percent": 100}, "abe"),
        ):
            with self.subTest(values):
                self.assertEqual(self.found(rule(**values)), expected)

    def test_orders(self):
        self.order(self.ada, "30", days=100)
        self.order(self.ada, "50", days=2, refunded="10")
        self.order(self.ada, "999", paid=0)
        self.order(self.ben, "20", days=5, cancelled_at=now())
        tea = self.order(self.eve, "5", days=1)
        insert(self.connection, "order_items", order_id=tea, title="Tea", quantity=1, unit_price="5")
        for values, expected in (
            ({}, "ae"),
            ({"operator": "equals", "value": 0}, "b"),
            ({"operator": "at_least", "value": 2}, "a"),
            ({"measure": "sum", "operator": "equals", "value": 70}, "a"),
            ({"measure": "average", "operator": "less", "value": 10}, "be"),
            ({"within_days": 30, "operator": "equals", "value": 1}, "ae"),
            ({"before_days": 30}, "a"),
            ({"product": "tea"}, "e"),
        ):
            with self.subTest(values):
                self.assertEqual(self.found(rule(type="orders", **values)), expected)

    def test_events_lists_and_mails(self):
        events.record(self.connection, self.ada, "viewed", "x", properties={"page": "Rome"})
        events.record(self.connection, self.ben, "mail_clicked", "x", happened_at=aware(now() - timedelta(days=9)))
        number = insert(self.connection, "lists", name="News")
        contacts.join(self.connection, number, self.eve)
        for values, expected in (
            ({"type": "event", "event": "viewed"}, "a"),
            ({"type": "event", "event": "viewed", "property": "page", "property_value": "Rome"}, "a"),
            ({"type": "event", "event": "viewed", "property": "page", "property_value": "Oslo"}, ""),
            ({"type": "event", "event": "viewed", "operator": "equals", "value": 0}, "be"),
            ({"type": "mail", "action": "clicked"}, "b"),
            ({"type": "mail", "action": "clicked", "within_days": 5}, ""),
            ({"type": "list", "list_id": number}, "e"),
            ({"type": "list", "list_id": number, "member": False}, "ab"),
        ):
            with self.subTest(values):
                self.assertEqual(self.found(rule(**values)), expected)

    def test_all_and_any(self):
        ada = {"type": "field", "field": "first_name", "operator": "equals", "value": "Ada"}
        eve = {"type": "field", "field": "email", "operator": "starts_with", "value": "eve"}
        both = [{"match": "any", "rules": [ada]}, {"match": "any", "rules": [eve]}]
        self.assertEqual(self.found({"match": "all", "groups": both}), "")
        self.assertEqual(self.found({"match": "any", "groups": both}), "ae")
        self.assertEqual(self.found({"match": "all", "groups": [{"match": "any", "rules": [ada, eve]}]}), "ae")
        self.assertEqual(self.found({"match": "all", "groups": []}), "abe")

    def test_mistakes(self):
        for definition in (
            None,
            {},
            {"groups": [{"rules": []}]},
            {"match": "or", "groups": [{"rules": [{"type": "sample", "percent": 5}]}]},
            rule(type="nothing"),
            rule(type="__init__"),
            rule(type=["x"]),
            rule(type="field", field="id; DROP TABLE contacts", operator="equals", value="1"),
            rule(type="field", field="email", operator="equals"),
            rule(type="orders", operator="; --", value=1),
            rule(type="orders", operator="more", value="1 OR 1=1"),
            rule(type="orders", within_days="1"),
            rule(type="list", list_id="1"),
            rule(type="created", after="yesterday"),
            {"match": "all", "groups": [{"rules": [{"type": "sample", "percent": 5}] * 61}]},
        ):
            with self.subTest(definition), self.assertRaises(SegmentError):
                segments.compile_definition(definition)

    def test_presets_count_and_match(self):
        for name, preset in PRESETS.items():
            with self.subTest(name):
                segments.count(self.connection, preset["definition"])
        self.assertEqual(
            segments.count(self.connection, {"match": "all", "groups": []}), {"contacts": 3, "mailable": 1}
        )
        definition = rule(type="field", field="country", operator="equals", value="DE")
        self.assertTrue(segments.matches(self.connection, definition, self.ada))
        self.assertFalse(segments.matches(self.connection, definition, self.eve))

    def test_audience(self):
        both = insert(self.connection, "lists", name="All")
        for number in (self.ada, self.ben, self.eve):
            contacts.join(self.connection, both, number)
        german = insert(
            self.connection,
            "segments",
            name="German",
            definition=rule(type="field", field="country", operator="equals", value="DE"),
        )

        def reached(**data):
            condition, values = segments.audience(self.connection, data)
            found = self.rows(f"SELECT id FROM contacts c WHERE {condition}", *values)
            return "".join(self.names[contact["id"]] for contact in found)

        included = [{"type": "list", "id": both}]
        # Only Ada may be mailed at all
        self.assertEqual(reached(include=included), "a")
        self.assertEqual(reached(include=[{"type": "all"}]), "a")
        self.assertEqual(reached(include=included, exclude=[{"type": "segment", "id": german}]), "")
        for data in (
            {},
            {"include": [{"type": "list", "id": 999}]},
            {"include": included, "exclude": [{"type": "segment", "id": 999}]},
        ):
            with self.subTest(data), self.assertRaises(SegmentError):
                reached(**data)

    def test_old_and_imported_events_are_marked(self):
        events.record(self.connection, self.ada, "a", "x", happened_at=aware(now() - timedelta(days=3)))
        events.record(self.connection, self.ada, "b", "x")
        self.assertEqual([e["imported"] for e in self.rows("SELECT imported FROM events ORDER BY id")], [1, 0])
        execute(self.connection, "DELETE FROM events")
        self.assertIsNone(to_utc(None))
