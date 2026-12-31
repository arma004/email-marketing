from datetime import datetime, timedelta
from decimal import Decimal
from unittest import mock

from db import ToolTest, settings

from email_marketing import contacts, events, flows, presets, sync
from email_marketing.connectors import Checkout, Item, Order
from email_marketing.database import execute, insert, now, row
from email_marketing.events import aware
from email_marketing.flows import FlowError

DAY = 1440


class FlowTest(ToolTest):
    def flow(self, steps, live=True, **definition):
        definition = {"trigger": {"type": "event", "event": "started"}, "steps": steps, **definition}
        number = insert(self.connection, "flows", name="Test", definition=definition)
        if live:
            flows.activate(self.connection, self.settings, number)
        self.connection.commit()
        return number

    def step(self, number="mail", content=None, **more):
        return {"id": number, "type": "mail", "mail_id": self.mail(content), **more}

    def happen(self, contact, name="started", properties=None, **more):
        events.record(self.connection, contact, name, "test", properties=properties, **more)
        execute(self.connection, "UPDATE events SET recorded_at = recorded_at - INTERVAL 60 SECOND")
        self.connection.commit()

    def work(self, minutes=0):
        """One round of the worker, after some time has passed."""
        if minutes:
            for table, columns in (
                ("flow_runs", ("started_at", "wake_at")),
                ("events", ("happened_at", "recorded_at")),
                ("flows", ("checked_at",)),
                ("messages", ("sent_at",)),
            ):
                changes = ", ".join(f"{column} = {column} - INTERVAL {minutes} MINUTE" for column in columns)
                execute(self.connection, f"UPDATE {table} SET {changes}")
        flows.start_runs(self.connection, self.settings)
        flows.advance(self.connection, self.settings)
        return self.send().sent

    def runs(self):
        return [(r["state"], r["reason"]) for r in self.rows("SELECT state, reason FROM flow_runs ORDER BY id")]

    def test_steps_in_order(self):
        ada = self.contact()
        wait = {"id": "wait", "type": "wait", "amount": 2, "unit": "days"}
        self.flow([self.step("one"), wait, self.step("two", {"en": {"subject": "Two", "blocks": []}})])
        self.happen(ada)
        self.assertEqual([self.work(), self.work(), self.work(DAY), self.work(DAY), self.work(DAY)], [1, 0, 0, 1, 0])
        self.assertEqual(self.runs(), [("done", None)])
        self.assertEqual(self.outbox.mails[-1].message["Subject"], "Two")

    def test_only_new_and_fresh_events_start(self):
        ada, ben = self.contact(), self.contact("ben")
        self.happen(ada)
        self.flow([self.step()])
        self.happen(ben, happened_at=aware(now() - timedelta(days=3)))
        self.assertEqual(self.work(), 0)

    def test_nobody_without_consent(self):
        self.flow([self.step()])
        self.happen(self.contact(state="pending"))
        self.happen(self.contact("ben", double=False))
        self.assertEqual((self.work(), self.runs()), (0, []))

    def test_leaving(self):
        wait = {"id": "wait", "type": "wait", "amount": 1, "unit": "days"}
        self.flow([wait, self.step()], exit=["order_placed"])
        ada, ben, eve = (self.contact(name) for name in ("ada", "ben", "eve"))
        for person in (ada, ben, eve):
            self.happen(person)
        self.work()
        self.happen(ada, "order_placed")
        contacts.withdraw(self.connection, ben, "test")
        self.assertEqual(self.work(DAY), 1)
        self.assertEqual(self.runs(), [("left", "goal reached"), ("left", "unsubscribed"), ("done", None)])

    def test_repetition(self):
        ada = self.contact()
        for repeat, expected in (
            ({"mode": "once"}, [1, 0, 0]),
            ({"mode": "days", "days": 5}, [1, 0, 1]),
            ({"mode": "always"}, [1, 1, 1]),
        ):
            with self.subTest(repeat):
                number = self.flow([self.step()], repeat=repeat)
                sent = []
                for pause in (0, 3 * DAY, 3 * DAY):
                    self.work(pause)
                    self.happen(ada)
                    sent.append(self.work())
                self.assertEqual(sent, expected)
                flows.stop(self.connection, number)

    def test_conditions_and_split(self):
        split = {
            "id": "split",
            "type": "split",
            "definition": {"match": "all", "groups": [{"rules": [{"type": "orders"}]}]},
            "yes": [self.step("yes", {"en": {"subject": "Yes", "blocks": []}})],
            "no": [{"id": "inner", "type": "split", "conditions": [
                {"property": "size", "operator": "more", "value": 5}], "yes": [], "no": []}],
        }  # fmt: skip
        self.flow([split, self.step("end")], trigger={
            "type": "event", "event": "started",
            "conditions": [{"property": "kind", "operator": "equals", "value": "Big"}],
        })  # fmt: skip
        ada, ben, eve = (self.contact(name) for name in ("ada", "ben", "eve"))
        self.order(ada)
        self.happen(ada, properties={"kind": "big"})
        self.happen(ben, properties={"kind": "big", "size": "9"})
        self.happen(eve, properties={"kind": "small"})
        self.assertEqual(self.work(), 3)
        self.assertEqual([m.recipient[:3] for m in self.outbox.mails].count("ada"), 2)

    def test_property_and_list_steps(self):
        number = insert(self.connection, "lists", name="L")
        ada = self.contact()
        self.flow([
            {"id": "p", "type": "property", "name": "vip", "value": "yes"},
            {"id": "l", "type": "list", "action": "add", "list_id": number},
            self.step(),
        ])  # fmt: skip
        self.happen(ada)
        self.work()
        self.assertIn("vip", self.one("SELECT properties FROM contacts"))
        self.assertEqual(self.one("SELECT COUNT(*) FROM list_members"), 1)

    def test_two_versions(self):
        self.flow([self.step(mail_b_id=self.mail({"en": {"subject": "B", "blocks": []}}))])
        for number in range(40):
            self.happen(self.contact(f"p{number}"))
        self.assertEqual(self.work(), 40)
        halves = [r["n"] for r in self.rows("SELECT COUNT(*) AS n FROM messages GROUP BY variant")]
        self.assertTrue(len(halves) == 2 and min(halves) > 8, halves)

    def test_segment_trigger(self):
        definition = {"match": "all", "groups": [{"rules": [{"type": "orders"}]}]}
        segment = insert(self.connection, "segments", name="S", definition=definition)
        old, new = self.contact("old"), self.contact("new")
        self.order(old)
        self.flow([self.step()], trigger={"type": "segment", "segment_id": segment})
        self.assertEqual(self.work(), 0)
        self.order(new)
        self.assertEqual(self.work(), 0)
        self.assertEqual(self.work(31), 1)
        self.assertEqual(self.outbox.mails[0].recipient, "new@example.com")
        self.assertEqual(self.work(31), 0)

    def test_date_trigger(self):
        day = datetime.now().astimezone()
        self.contact("ada", properties={"birthday": f"1990-{day:%m-%d}"})
        self.contact("ben", properties={"birthday": f"{day + timedelta(days=40):%m-%d}"})
        self.flow([self.step()], trigger={"type": "date", "property": "birthday"}, repeat={"mode": "always"})
        self.assertEqual([self.work(), self.work(61)], [1, 0])

    def test_pause_and_stop(self):
        ada, ben = self.contact(), self.contact("ben")
        number = self.flow([self.step()])
        execute(self.connection, "UPDATE flows SET state = 'paused'")
        self.happen(ada)
        self.assertEqual(self.work(), 0)
        flows.activate(self.connection, self.settings, number)
        self.assertEqual(self.work(), 0)
        self.happen(ben)
        flows.start_runs(self.connection, self.settings)
        flows.advance(self.connection, self.settings)
        flows.stop(self.connection, number)
        self.assertEqual(self.send().sent, 0)
        self.assertEqual(self.rows("SELECT state FROM flow_runs"), [{"state": "done"}])

    def test_wake(self):
        berlin = settings()
        monday = datetime(2026, 1, 5, 12)
        for step, expected in (
            ({"amount": 90, "unit": "minutes"}, datetime(2026, 1, 5, 13, 30)),
            ({"amount": 0, "unit": "days", "at": "10:00"}, datetime(2026, 1, 6, 9)),
            ({"amount": 1, "unit": "days", "at": "15:00"}, datetime(2026, 1, 6, 14)),
            ({"amount": 0, "unit": "days", "at": "10:00", "weekdays": [5]}, datetime(2026, 1, 10, 9)),
            # In summer the same time of day is one hour earlier in UTC
            ({"amount": 100, "unit": "days", "at": "10:00"}, datetime(2026, 4, 16, 8)),
        ):
            with self.subTest(step):
                self.assertEqual(flows.wake(berlin, step, monday), expected)

    def test_mistakes(self):
        mail = self.step()
        wait = {"id": "w", "type": "wait", "amount": 1, "unit": "days"}
        for steps, more in (
            ([], {}),
            ([wait], {}),
            ([mail, mail], {}),
            ([{**mail, "mail_id": 999}], {}),
            ([{**wait, "unit": "years"}, mail], {}),
            ([{**wait, "amount": 9999}, mail], {}),
            ([{**wait, "at": "25:00"}, mail], {}),
            ([mail, {"id": "x", "type": "webhook"}], {}),
            ([mail], {"trigger": {}}),
            ([mail], {"trigger": {"type": "segment", "segment_id": 9}}),
            ([mail], {"repeat": {"mode": "days"}}),
            ([mail], {"audience": {"groups": "x"}}),
            ([self.step(content={"en": {"subject": "{{ x", "blocks": []}})], {}),
        ):
            with self.subTest(steps=steps, more=more), self.assertRaises(FlowError):
                self.flow(steps, **more)

    def test_abandoned_checkout_from_the_shop_to_the_mail(self):
        number = presets.create(self.connection, self.settings, "abandoned_checkout")
        flows.activate(self.connection, self.settings, number)
        self.contact("ada", language="de", first_name="Ada")
        self.contact("ben")

        def checkout(name, **more):
            items = [Item("Green tea", 2, Decimal("7.50"), image_url="https://shop.example.com/t.jpg")]
            url = f"https://shop.example.com/checkouts/{name}"
            value = Checkout(name, f"{name}@example.com", url, aware(now()), Decimal(15), "EUR", items=items, **more)
            sync.save_checkout(self.connection, "sample", value)

        checkout("ada")
        checkout("ben")
        execute(self.connection, "UPDATE events SET recorded_at = recorded_at - INTERVAL 60 SECOND")
        self.assertEqual(self.work(), 0)
        checkout("ben", completed_at=aware(now()))
        self.assertEqual(self.work(121), 1)
        html = self.outbox.html()
        self.assertIn("Green tea", html)
        self.assertIn("Hallo Ada,", html)
        self.assertEqual(self.outbox.mails[0].message["Subject"], "Du hast etwas vergessen")
        order = Order("1", "#1", "ada@example.com", aware(now()), True, Decimal(15), "EUR")
        sync.save_order(self.connection, "sample", order)
        self.assertEqual(self.work(2 * DAY), 0)
        self.assertEqual(self.runs(), [("left", "goal reached")] * 2)

    def test_all_presets_can_go_live(self):
        for key, preset in presets.PRESETS.items():
            with self.subTest(key):
                number = presets.create(self.connection, self.settings, key)
                flows.activate(self.connection, self.settings, number)
                self.assertEqual(row(self.connection, "SELECT state FROM flows WHERE id = %s", number)["state"], "live")
                for mail in preset["mails"].values():
                    self.assertEqual(set(mail["content"]), {"en", "de"})

    def test_win_back_restarts_with_every_order(self):
        number = presets.create(self.connection, self.settings, "win_back")
        flows.activate(self.connection, self.settings, number)
        ada = self.contact()
        self.happen(ada, "order_placed")
        self.work()
        self.happen(ada, "order_placed")
        self.work()
        self.assertEqual(self.runs()[0], ("left", "goal reached"))
        self.assertEqual(self.runs()[1][0], "active")

    def test_broken_mail_does_not_stop_the_flow_for_others(self):
        self.flow([self.step(content={"en": {"subject": "{{ 1 / (first_name | length) }}", "blocks": []}})], live=False)
        with mock.patch.object(flows, "_try_mail"):
            flows.activate(self.connection, self.settings, self.one("SELECT id FROM flows"))
        self.happen(self.contact("ada", first_name="Ada"))
        self.happen(self.contact("ben"))
        self.assertEqual(self.work(), 1)
