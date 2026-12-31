import copy
import gzip
import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

import requests
from db import ToolTest
from import_account import ACCOUNT, Answer, Session, consent, entry, profile

from email_marketing import contacts, countries, flows, pictures, reports, segments
from email_marketing.importers import klaviyo
from email_marketing.importers.klaviyo.history import clean
from email_marketing.importers.klaviyo.templates import translate


class ClientTest(unittest.TestCase):
    def setUp(self):
        patch = mock.patch("time.sleep")
        self.sleep = patch.start()
        self.addCleanup(patch.stop)
        self.session = Session()
        self.client = klaviyo.Client("secret-key", self.session)

    def test_pages(self):
        self.assertEqual(len(list(self.client.all("/api/profiles"))), 8)
        url, _, headers = self.session.calls[0]
        self.assertEqual(headers["Authorization"], "Klaviyo-API-Key secret-key")
        self.assertNotIn("secret-key", url)

    def test_waits_when_busy(self):
        self.session.before = [Answer(429, headers={"Retry-After": "17"}), requests.ConnectionError(), Answer(503)]
        self.assertEqual(len(self.client.get("/api/lists")["data"]), 2)
        self.assertEqual(self.sleep.call_args_list[0], mock.call(17))

    def test_problems_never_show_the_key(self):
        for status, text in ((401, "does not accept"), (403, "may not read"), (400, "refused")):
            self.session.before = [Answer(status, {"errors": [{"detail": "x"}]})]
            with self.assertRaisesRegex(klaviyo.KlaviyoError, text) as caught:
                self.client.get("/api/lists")
            self.assertNotIn("secret-key", str(caught.exception))

    def test_the_key_stays_with_klaviyo(self):
        with self.assertRaises(klaviyo.KlaviyoError):
            self.client.get("https://a.klaviyo.com.evil.example/api")
        self.assertIsNone(self.client.picture("https://intern.example.com/x.png"))
        self.assertIsNone(self.client.picture("http://www.klaviyo.com/x.png"))
        self.assertEqual(self.session.calls, [])
        self.client.picture("https://d1.cloudfront.net/x.png")
        self.assertIsNone(self.session.calls[0][2])

    def test_export(self):
        with tempfile.TemporaryDirectory() as folder:
            client = klaviyo.Client("secret-key", self.session, Path(folder, "copy"))
            list(client.all("/api/lists/L1/profiles"))
            list(client.all("/api/profiles"))
            file = Path(folder, "copy", "profiles.jsonl.gz")
            lines = gzip.open(file, "rt", encoding="utf-8").read().splitlines()
            self.assertEqual(sum(len(json.loads(line)["answer"]["data"]) for line in lines), 8)
            self.assertTrue(Path(folder, "copy", "lists_profiles.jsonl.gz").exists())
            if os.name == "posix":
                self.assertEqual(file.stat().st_mode & 0o777, 0o600)


class TemplateTest(unittest.TestCase):
    def test_known_parts(self):
        for source, expected in (
            ("{{ first_name|default:'you' }}", "{{ first_name | default('you') }}"),
            ("{{ person|lookup:'plan'|default:\"none\" }}", "{{ properties['plan'] | default(\"none\") }}"),
            ("{{ person|lookup:'$first_name' }}", "{{ first_name }}"),
            ("{{person.plan|title}}", "{{ properties.plan | title }}"),
            ("{% current_year %}", "{{ year }}"),
            ("{% unsubscribe_link %}", "{{ unsubscribe_url }}"),
            ("{% coupon_code 'Welcome 10' %}", "{{ coupon.WELCOME_10 }}"),
            ("{# note #}", ""),
            ("{{ person.first_name|default:&#39;you&#39; }}", "{{ first_name | default('you') }}"),
            ("{% if person.plan == 'gold' and first_name %}x{% endif %}",
             "{% if properties.plan == 'gold' and first_name %}x{% endif %}"),
        ):  # fmt: skip
            found = translate(source)
            self.assertEqual((found.text, found.unknown), (expected, []), source)

    def test_products_of_a_checkout(self):
        found = translate(
            "{% for item in event.extra.line_items %}{{ item.product.title }} {{ item.quantity }}{% endfor %}"
        )
        self.assertEqual(found.unknown, [])
        self.assertIn("{{ item.title }} {{ item.quantity }}{% endfor %}", found.text)

    def test_unknown_parts_are_left_out_and_listed(self):
        found = translate("a{% if feeds.x %}b{% else %}c{% endif %}{{ feeds.y|weird }}{% if first_name %}d")
        self.assertEqual(found.text, "abc{% if first_name %}d{% endif %}")
        self.assertEqual(len(found.unknown), 3)

    def test_nothing_dangerous_gets_through(self):
        for source in ("{{ ''.__class__ }}", "{{ person.__class__.__mro__ }}", "{{ event|lookup:'a\\\\']' }}",
                       "{% include 'x' %}", "{{ first_name|attr:'x' }}", "{{ first_name()|title }}"):  # fmt: skip
            self.assertEqual(translate(source).text, "", source)


class PieceTest(unittest.TestCase):
    def test_countries(self):
        for name, expected in (
            ("Germany", "DE"),
            ("de", "DE"),
            ("Côte d'Ivoire", "CI"),
            ("Nowhere", None),
            (None, None),
        ):
            self.assertEqual(countries.code(name), expected)

    def test_events_lose_private_data(self):
        source = {"Subject": "x", "ip": "1", "Client IP": "1", "Shipping Address": "s", "$extra": {}, "tags": ["a", {}]}
        self.assertEqual(clean(source), {"Subject": "x", "tags": ["a"]})


class ImportTest(ToolTest):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patch = mock.patch.object(pictures, "FOLDER", Path(folder.name, "media"))
        patch.start()
        self.addCleanup(patch.stop)
        self.media = Path(folder.name, "media")
        self.session = Session()

    def run_import(self, **options):
        client = klaviyo.Client("key", self.session)
        return klaviyo.run(self.connection, options.pop("settings", self.settings), client, **options)

    def person(self, name):
        return self.rows("SELECT * FROM contacts WHERE email = %s", f"{name}@example.com")[0]

    def test_people(self):
        report = self.run_import(parts=["people"])
        ada = self.person("ada")
        self.assertEqual((ada["first_name"], ada["language"], ada["country"]), ("Ada", "de", "DE"))
        self.assertEqual(json.loads(ada["properties"]), {"city": "Berlin", "plan": "gold"})
        self.assertEqual(ada["created_at"], datetime(2024, 5, 6, 7, 8, 9))
        self.assertEqual((ada["consent_state"], ada["consent_at"]), ("subscribed", datetime(2026, 1, 2, 3, 4, 5)))
        self.assertEqual(self.one("SELECT wording FROM consent_log WHERE contact_id = %s", ada["id"]),
                         "Import: FORM Newsletter")  # fmt: skip
        self.assertEqual(contacts.counts(self.connection, True)["mailable"], 1)
        self.assertEqual(contacts.counts(self.connection, False)["mailable"], 2)
        self.assertIsNone(self.person("fay")["consent_state"])
        self.assertEqual(self.person("eve")["consent_state"], "unsubscribed")
        reasons = {row["reason"] for row in self.rows("SELECT reason FROM suppressions")}
        self.assertEqual(reasons, {"unsubscribed", "hard_bounce", "complaint", "manual"})
        numbers = report.numbers["people"]
        self.assertEqual((numbers["profiles in the old tool"], numbers["saved"]), (8, 7))
        self.assertEqual(numbers["may be mailed according to the old tool"], 2)
        self.assertEqual(numbers["of them may be mailed here"], 1)
        self.assertIn("1 contacts never confirmed", " ".join(report.remarks["people"]))
        self.assertNotIn("@", " ".join(report.lines()))

    def test_repeating_changes_nothing(self):
        self.run_import()
        tables = ["contacts", "consent_log", "suppressions", "list_members", "events", "mails", "segments", "flows",
                  "campaigns", "lists"]  # fmt: skip
        before = {table: self.rows(f"SELECT * FROM {table} ORDER BY 1, 2") for table in tables}
        self.run_import()
        for table in tables:
            self.assertEqual(self.rows(f"SELECT * FROM {table} ORDER BY 1, 2"), before[table], table)

    def test_a_later_import_brings_changes(self):
        self.run_import(parts=["people", "lists"])
        account = self.session.account
        account["/api/profiles"][0]["attributes"]["subscriptions"] = consent("UNSUBSCRIBED", blocked=["UNSUBSCRIBE"])
        again = consent(at="2026-04-01T00:00:00+00:00")
        account["/api/profiles"][2]["attributes"]["subscriptions"] = again
        account["/api/lists/L1/profiles"] = account["/api/lists/L1/profiles"][1:]
        report = self.run_import(parts=["people", "lists"])
        self.assertFalse(contacts.may_receive_marketing(self.connection, self.person("ada")["id"], True))
        self.assertTrue(contacts.may_receive_marketing(self.connection, self.person("cy")["id"], True))
        self.assertEqual(self.one("SELECT COUNT(*) FROM list_members"), 0)
        self.assertEqual(report.numbers["lists"]["memberships ended since the last import"], 1)

    def test_a_withdrawal_here_wins_over_an_older_signup(self):
        number = self.contact("ada")
        contacts.withdraw(self.connection, number, "test")
        self.run_import(parts=["people"])
        self.assertFalse(contacts.may_receive_marketing(self.connection, number, True))

    def test_deleted_people_stay_deleted(self):
        contacts.suppress(self.connection, "ada@example.com", "deleted")
        report = self.run_import(parts=["people", "events"])
        self.assertEqual(self.rows("SELECT 1 FROM contacts WHERE email = 'ada@example.com'"), [])
        self.assertEqual(report.numbers["people"]["left out: deleted here on request"], 1)

    def test_blocked_without_a_reason(self):
        self.session.account["/api/profiles"] = [
            profile("P1", "ada@example.com", consent(can_receive_email_marketing=False))
        ]
        self.run_import(parts=["people"])
        self.assertEqual(contacts.counts(self.connection, False)["mailable"], 0)

    def test_events_keep_their_time_and_start_nothing(self):
        report = self.run_import(parts=["people", "events"])
        found = self.rows("SELECT * FROM events ORDER BY happened_at")
        self.assertEqual([event["type"] for event in found], ["mail_opened", "viewed_product", "placed_order"])
        self.assertEqual(found[0]["happened_at"], datetime(2026, 3, 1, 10))
        self.assertTrue(all(event["imported"] for event in found))
        self.assertEqual(json.loads(found[0]["properties"]), {"Subject": "Spring"})
        self.assertEqual(json.loads(found[2]["properties"]), {"$value": 12.5})
        self.assertEqual(report.numbers["events"]["left out: contact was not imported"], 1)

    def test_events_go_on_after_an_interruption(self):
        real, calls = self.session.get, []

        def broken(url, **options):
            if "/api/events" in url:
                calls.append(url)
                if len(calls) == 2:
                    return Answer(400, {"errors": []})
            return real(url, **options)

        with mock.patch.object(self.session, "get", broken), self.assertRaises(klaviyo.KlaviyoError):
            self.run_import(parts=["people", "events"])
        self.assertEqual(self.one("SELECT COUNT(*) FROM events"), 2)
        self.session.calls.clear()
        self.run_import(parts=["events"])
        self.assertEqual(self.one("SELECT COUNT(*) FROM events"), 3)
        asked = [params["filter"] for _, params, _ in self.session.calls if params and "filter" in params]
        self.assertEqual(asked, ["greater-or-equal(datetime,2026-03-01T10:00:00Z)"])

    def test_dry_run_saves_nothing(self):
        report = self.run_import(dry_run=True)
        for table in ("contacts", "suppressions", "lists", "events", "mails", "segments", "flows", "campaigns",
                      "sync_state"):  # fmt: skip
            self.assertEqual(self.one(f"SELECT COUNT(*) FROM {table}"), 0, table)
        self.assertFalse(self.media.exists())
        self.assertEqual(report.numbers["people"]["saved"], 7)
        self.assertEqual(report.numbers["flows"]["flows, all of them switched off"], 2)

    def test_mails(self):
        self.run_import(parts=["mails"])
        mail = self.rows("SELECT * FROM mails")[0]
        content = json.loads(mail["content"])["en"]
        self.assertIn("{{ first_name | default('friend') }}", content["html"])
        self.assertNotIn("cloudfront", content["html"])
        self.assertIn(f'src="{self.settings.web.public_url}/media/', content["html"])
        self.assertEqual(len(list(self.media.iterdir())), 1)
        self.assertIn("magic", mail["notes"])
        self.assertIn("another server: https://pictures.example.com", mail["notes"])
        self.assertIn("no subject", mail["notes"])

    def test_edited_mails_stay(self):
        self.run_import(parts=["mails"])
        with self.connection.cursor() as cursor:
            cursor.execute("UPDATE mails SET name = 'Mine'")
        self.connection.commit()
        self.run_import(parts=["mails"])
        self.assertEqual(self.one("SELECT name FROM mails"), "Mine")

    def test_campaigns_become_an_archive(self):
        self.run_import()
        found = self.rows("SELECT * FROM campaigns")
        self.assertEqual([(c["name"], c["state"]) for c in found], [("Spring sale", "archived")])
        self.assertEqual(found[0]["started_at"], datetime(2026, 3, 1, 9))
        audience = json.loads(found[0]["audience"])
        self.assertEqual(([e["type"] for e in audience["include"]], len(audience["exclude"])), (["list", "segment"], 1))
        self.assertEqual(self.one("SELECT COUNT(*) FROM mails WHERE external_id LIKE 'variation:%%'"), 2)
        self.assertEqual(self.one("SELECT COUNT(*) FROM messages"), 0)

    def test_segments(self):
        self.run_import(parts=["people", "lists", "segments"])
        good, leaving = self.rows("SELECT * FROM segments ORDER BY name")
        rules = [group["rules"] for group in json.loads(good["definition"])["groups"]]
        self.assertEqual(rules[0], [{"type": "orders", "measure": "count", "operator": "at_least", "value": 2,
                                     "within_days": 28}])  # fmt: skip
        self.assertEqual([rule["type"] for rule in rules[1]], ["list", "property"])
        self.assertEqual(rules[2], [{"type": "consent", "value": "mailable"}])
        self.assertIsNone(good["notes"])
        self.order(self.person("ada")["id"])
        self.order(self.person("ada")["id"])
        self.assertEqual(segments.count(self.connection, json.loads(good["definition"]))["contacts"], 1)
        # What cannot be translated must never reach too many people
        self.assertEqual(segments.count(self.connection, json.loads(leaving["definition"]))["contacts"], 0)
        self.assertIn("churn_probability", leaving["notes"])

    def test_flow_with_a_split(self):
        self.run_import()
        flow = self.rows("SELECT * FROM flows WHERE name = 'Checkout'")[0]
        definition = json.loads(flow["definition"])
        self.assertEqual((flow["state"], flow["live_since"]), ("draft", None))
        self.assertEqual(definition["trigger"], {
            "type": "event", "event": "checkout_started",
            "conditions": [{"property": "total", "operator": "more", "value": 10}],
        })  # fmt: skip
        self.assertEqual((definition["exit"], definition["repeat"]), (["order_placed"], {"mode": "days", "days": 30}))
        wait, split, second, last = definition["steps"]
        self.assertEqual((wait["amount"], wait["unit"], wait["at"], wait["weekdays"]), (4, "hours", "10:00", [0, 4]))
        self.assertEqual(split["definition"]["groups"][0]["rules"][0]["type"], "orders")
        self.assertEqual([len(split["yes"]), len(split["no"])], [1, 1])
        self.assertTrue(split["yes"][0]["ignore_limit"])
        self.assertEqual((second["amount"], second["unit"]), (30, "hours"))
        self.assertEqual(last["type"], "mail")
        for text in ("send-sms", "switched off in the old tool", "The flow in the old tool", "First time?"):
            self.assertIn(text, flow["notes"])
        html = self.one("SELECT content FROM mails WHERE external_id = 'flow:3'")
        self.assertIn("{{ checkout.url }}", html)
        flows.validate(self.connection, definition)

    def test_flow_with_a_test_and_branches(self):
        self.run_import()
        definition = json.loads(self.one("SELECT definition FROM flows WHERE name = 'Welcome'"))
        mail, split = definition["steps"]
        self.assertNotEqual(mail["mail_id"], mail["mail_b_id"])
        self.assertEqual(definition["trigger"]["event"], "list_joined")
        self.assertEqual(split["yes"][0]["name"], "level")
        self.assertEqual(split["no"][0]["yes"][0]["type"], "list")
        self.assertEqual(split["no"][0]["no"], [])
        flows.validate(self.connection, definition)

    def test_a_loop_does_not_hang(self):
        account = copy.deepcopy(ACCOUNT)
        account["/api/flows"] = [entry("flow", "F1", name="Loop", status="live", archived=False)]
        account["/api/flows/F1"]["attributes"]["definition"]["actions"][-1]["links"]["next"] = "1"
        self.session = Session(account)
        self.run_import(parts=["flows"])
        self.assertIn("not clear", self.one("SELECT notes FROM flows"))

    def test_nothing_starts_or_is_sent(self):
        self.run_import()
        self.assertEqual(flows.start_runs(self.connection, self.settings), 0)
        self.send()
        self.assertEqual(self.outbox.mails, [])
        self.assertEqual(self.one("SELECT COUNT(*) FROM flow_runs"), 0)

    def test_results_of_an_old_campaign(self):
        event = self.session.account["/api/events"][0]
        event["attributes"]["event_properties"]["Campaign Name"] = "Spring sale"
        self.run_import()
        campaign = self.rows("SELECT * FROM campaigns")[0]
        found = reports.archive(self.connection, campaign)
        self.assertEqual(found, {"received": 0, "opened": 1, "clicked": 0})
