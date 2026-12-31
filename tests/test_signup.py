import base64
import hashlib
import hmac
import json
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from unittest import mock

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.x509.oid import NameOID
from db import SETTINGS, ToolTest, settings

from email_marketing import bounces, contacts, flows, privacy, queue, signup, sync, worker
from email_marketing.bounces import ReportError
from email_marketing.connectors import Consent, Customer, sample
from email_marketing.database import execute, insert, now, row
from email_marketing.settings import SettingsError
from email_marketing.tokens import TokenError


class SignupTest(ToolTest):
    def request(self, email="new@example.com", **more):
        result = signup.request(self.connection, self.settings, email, "form", "Yes, please", **more)
        self.connection.commit()
        return result

    def token(self, kind="confirm"):
        return re.search(rf"/{kind}/([^\"]+)", self.outbox.html())[1]

    def contact_row(self, email="new@example.com"):
        return row(self.connection, "SELECT * FROM contacts WHERE email = %s", email)

    def test_signup_and_confirmation(self):
        news = insert(self.connection, "lists", name="News")
        self.request("New@Example.com", language="de", first_name="Nele", list_id=news)
        self.assertEqual(self.contact_row()["consent_state"], "pending")
        self.assertEqual(self.send().sent, 1)
        mail = self.outbox.mails[0].message
        self.assertEqual(mail["Subject"], "Bitte bestätige deine Anmeldung")
        self.assertIsNone(mail["List-Unsubscribe"])
        self.assertNotIn("/c/", self.outbox.html())
        self.assertEqual(self.one("SELECT COUNT(*) FROM list_members"), 0)
        signup.confirm(self.connection, self.token())
        signup.confirm(self.connection, self.token())
        self.assertTrue(contacts.may_receive_marketing(self.connection, self.contact_row()["id"], True))
        self.assertEqual(self.one("SELECT COUNT(*) FROM list_members"), 1)
        self.assertEqual(self.one("SELECT COUNT(*) FROM events WHERE type = 'signup_confirmed'"), 1)
        log = self.rows("SELECT state, double_opt_in, wording FROM consent_log ORDER BY id")
        self.assertEqual([(e["state"], e["double_opt_in"], e["wording"]) for e in log],
                         [("pending", 0, "Yes, please"), ("subscribed", 1, "Yes, please")])  # fmt: skip

    def test_nobody_can_flood_a_mailbox(self):
        self.assertEqual([self.request() for _ in range(3)], ["confirmation planned", "too often", "too often"])
        for _ in range(4):
            execute(self.connection, "UPDATE messages SET created_at = created_at - INTERVAL 11 MINUTE")
            last = self.request()
        self.assertEqual(last, "too often")
        self.assertEqual(self.one("SELECT COUNT(*) FROM messages"), 3)

    def test_known_people_are_left_alone(self):
        ada = self.contact(first_name="Ada")
        self.assertEqual(self.request("ada@example.com", first_name="Evil"), "already subscribed")
        self.contact("ben", state="unsubscribed", first_name="Ben")
        self.request("ben@example.com", first_name="Evil")
        self.assertEqual(self.contact_row("ben@example.com")["first_name"], "Ben")
        self.assertEqual(self.contact_row("ada@example.com")["id"], ada)

    def test_wrong_links(self):
        self.request()
        self.send()
        token = self.token()
        for wrong in ("", token[:-3], "a.b.c"):
            with self.subTest(wrong), self.assertRaises(TokenError):
                signup.confirm(self.connection, wrong)
        with mock.patch.object(signup, "CONFIRM_SECONDS", -1), self.assertRaises(TokenError):
            signup.confirm(self.connection, token)
        with mock.patch.dict("os.environ", {"EMAIL_MARKETING_SECRET_KEY": "short"}), self.assertRaises(SettingsError):
            signup.confirm(self.connection, token)

    def test_unsubscribe_and_come_back(self):
        self.request()
        self.send()
        old = self.token()
        signup.confirm(self.connection, old)
        person = self.contact_row()
        token = signup.tokens.create("contact", [person["id"], None])
        signup.unsubscribe(self.connection, token)
        self.assertTrue(contacts.is_suppressed(self.connection, person["email"]))
        with self.assertRaises(TokenError):
            signup.confirm(self.connection, old)
        execute(self.connection, "UPDATE messages SET created_at = created_at - INTERVAL 1 HOUR")
        execute(self.connection, "UPDATE contacts SET consent_at = consent_at - INTERVAL 1 HOUR")
        execute(self.connection, "UPDATE consent_log SET happened_at = happened_at - INTERVAL 1 HOUR")
        self.assertEqual(self.request(), "confirmation planned")
        self.send()
        signup.confirm(self.connection, self.token())
        self.assertTrue(contacts.may_receive_marketing(self.connection, person["id"], True))

    def test_blocked_addresses_get_nothing(self):
        contacts.suppress(self.connection, "new@example.com", "complaint")
        self.assertEqual(self.request(), "blocked")

    def test_consent_goes_back_to_the_shop(self):
        ada = self.contact()
        contacts.link(self.connection, "sample", "7", ada)
        contacts.withdraw(self.connection, ada, "test")
        self.contact("ben")
        shop = mock.Mock()
        shop.write_consent.side_effect = [False, True]
        self.assertEqual(signup.write_back(self.connection, "sample", shop), 0)
        self.assertEqual(signup.write_back(self.connection, "sample", shop), 0)
        execute(self.connection, "UPDATE consent_outbox SET next_at = UTC_TIMESTAMP()")
        self.assertEqual(signup.write_back(self.connection, "sample", shop), 1)
        self.assertEqual(shop.write_consent.call_args.args[:2], ("7", "unsubscribed"))
        self.assertEqual(self.one("SELECT COUNT(*) FROM consent_outbox"), 0)

    def test_newer_signup_in_the_shop_counts(self):
        ada = self.contact()
        contacts.withdraw(self.connection, ada, "test")
        for moment, expected in ((now() - timedelta(days=1), False), (now() + timedelta(seconds=5), True)):
            execute(self.connection, "UPDATE contacts SET consent_at = consent_at - INTERVAL 1 HOUR")
            consent = Consent("subscribed", moment.replace(tzinfo=timezone.utc), True)
            sync.save_customer(self.connection, "sample", Customer("7", "ada@example.com", consent=consent))
            self.assertIs(contacts.may_receive_marketing(self.connection, ada, True), expected)


class PrivacyTest(ToolTest):
    def test_export_and_erase(self):
        sync.run(self.connection, "sample", sample.Sample())
        email = "ada.berg.0@example.com"
        person = self.one("SELECT id FROM contacts WHERE email = %s", email)
        data = privacy.export(self.connection, person)
        self.assertEqual(data["contact"]["email"], email)
        self.assertTrue(data["orders"][0]["items"] and data["events"] and data["checkouts"])
        json.dumps(data, default=str)
        contacts.suppress(self.connection, email, "complaint")
        self.assertTrue(privacy.erase(self.connection, person))
        self.assertFalse(privacy.erase(self.connection, person))
        sync.run(self.connection, "sample", sample.Sample(), full=True)
        self.assertEqual(self.one("SELECT COUNT(*) FROM contacts WHERE email = %s", email), 0)
        self.assertEqual(self.one("SELECT COUNT(*) FROM orders WHERE contact_id IS NULL"), 1)
        for table in ("events", "messages", "checkouts", "consent_log"):
            self.assertEqual(self.one(f"SELECT COUNT(*) FROM {table} WHERE contact_id = %s", person), 0)

    def test_every_table_with_people_is_covered(self):
        """A new table with contacts has to be added to the export, or here with a reason."""
        tables = {
            r["name"]
            for r in self.rows(
                "SELECT table_name AS name FROM information_schema.columns"
                " WHERE table_schema = DATABASE() AND column_name = 'contact_id'"
            )
        }
        exported = {"contact_sources", "consent_log", "list_members", "messages", "events", "flow_runs", "checkouts",
                    "coupons", "orders"}  # fmt: skip
        only_work_lists = {"campaign_recipients", "flow_seen", "consent_outbox"}
        self.assertEqual(tables, exported | only_work_lists)

    def test_clean_up(self):
        old = datetime.now(timezone.utc) - timedelta(days=40)
        for name, moment in (("old", old), ("new", datetime.now(timezone.utc)), ("buyer", old)):
            person = contacts.save(self.connection, f"{name}@example.com")
            contacts.record_consent(self.connection, person, "pending", "form", moment)
        self.order(person)
        privacy.clean_up(self.connection, self.settings)
        self.assertEqual(self.one("SELECT GROUP_CONCAT(email ORDER BY id) FROM contacts"),
                         "new@example.com,buyer@example.com")  # fmt: skip


class BounceTest(ToolTest):
    def sent(self, name="ada"):
        person = self.contact(name)
        flow = insert(self.connection, "flows", name="F", state="live", definition={})
        version = queue.mails.snapshot(self.connection, self.mail())
        queue.enqueue(self.connection, person, f"k{flow}", "flow", version, flow_id=flow)
        self.connection.commit()
        self.send()
        return self.outbox.mails[-1].reference

    def test_brevo_and_postmark(self):
        reference = self.sent()
        body = {"event": "hard_bounce", "email": "Ada@example.com", "message-id": f"<{reference}>"}
        reports = bounces.read("brevo", json.dumps(body).encode())
        self.assertEqual(bounces.apply(self.connection, reports), 1)
        self.assertIsNotNone(self.one("SELECT bounced_at FROM messages"))
        self.assertTrue(contacts.is_undeliverable(self.connection, "ada@example.com"))
        self.sent("ben")
        body = {"RecordType": "SpamComplaint", "Email": "ben@example.com", "MessageID": "id-2"}
        bounces.apply(self.connection, bounces.read("postmark", json.dumps(body).encode()))
        self.assertIsNotNone(self.one("SELECT complained_at FROM messages ORDER BY id DESC LIMIT 1"))
        self.assertEqual(self.one("SELECT consent_state FROM contacts WHERE email LIKE 'ben%%'"), "unsubscribed")

    def test_soft_bounce_blocks_nobody(self):
        self.sent()
        body = {"RecordType": "Bounce", "TypeCode": 2, "Email": "ada@example.com", "MessageID": "id-1"}
        bounces.apply(self.connection, bounces.read("postmark", json.dumps(body).encode()))
        self.assertFalse(contacts.is_suppressed(self.connection, "ada@example.com"))

    def test_mailgun_signature(self):
        stamp = str(int(time.time()))
        with mock.patch.dict("os.environ", {"EMAIL_MARKETING_MAILGUN_SIGNING_KEY": "key"}):
            signature = hmac.new(b"key", f"{stamp}abc".encode(), hashlib.sha256).hexdigest()
            body = {
                "signature": {"timestamp": stamp, "token": "abc", "signature": signature},
                "event-data": {"event": "failed", "severity": "permanent", "recipient": "ada@example.com"},
            }
            self.assertEqual(bounces.read("mailgun", json.dumps(body).encode())[0].kind, "hard")
            body["signature"]["token"] = "abd"
            with self.assertRaises(ReportError):
                bounces.read("mailgun", json.dumps(body).encode())

    def test_ses(self):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "sns.amazonaws.com")])
        day = datetime.now(timezone.utc)
        certificate = (
            x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(1).not_valid_before(day).not_valid_after(day + timedelta(days=1)).sign(key, hashes.SHA256())
        )  # fmt: skip
        answer = mock.Mock(status_code=200, content=certificate.public_bytes(serialization.Encoding.PEM))
        get = mock.Mock(return_value=answer)
        bounce = {"bounceType": "Permanent", "bouncedRecipients": [{"emailAddress": "ada@example.com"}]}
        data = {
            "Type": "Notification",
            "MessageId": "1",
            "TopicArn": "arn:aws:sns:eu-central-1:1:mail",
            "Message": json.dumps({"notificationType": "Bounce", "bounce": bounce, "mail": {"messageId": "id-1"}}),
            "Timestamp": "2026-01-01T00:00:00.000Z",
            "SignatureVersion": "2",
            "SigningCertURL": "https://sns.eu-central-1.amazonaws.com/x.pem",
        }

        def signed(**changes):
            entry = {**data, **changes}
            names = ("Message", "MessageId", "Timestamp", "TopicArn", "Type")
            text = "".join(f"{name}\n{entry[name]}\n" for name in names)
            signature = key.sign(text.encode(), padding.PKCS1v15(), hashes.SHA256())
            return {**entry, "Signature": base64.b64encode(signature).decode()}

        with mock.patch.dict("os.environ", {"EMAIL_MARKETING_SES_TOPIC_ARN": data["TopicArn"]}):
            reports = bounces.read("ses", json.dumps(signed()).encode(), get)
            self.assertEqual((reports[0].kind, reports[0].references), ("hard", ("id-1",)))
            for wrong in (
                {**signed(), "Message": data["Message"].replace("ada", "ben")},
                signed(SigningCertURL="https://sns.evil.example/x.pem"),
                signed(SigningCertURL="https://sns.eu-central-1.amazonaws.com.evil.example/x.pem"),
                signed(TopicArn="arn:aws:sns:eu-central-1:2:other"),
            ):
                with self.subTest(wrong["SigningCertURL"]), self.assertRaises(ReportError):
                    bounces.read("ses", json.dumps(wrong).encode(), get)

    def test_strange_reports(self):
        for provider, body in (("brevo", b"[]"), ("brevo", b"{"), ("postmark", b"{}"), ("ses", b"{}")):
            with self.subTest(provider, body=body), self.assertRaises(ReportError):
                bounces.read(provider, body)

    def test_too_many_bounces_stop_everything(self):
        self.sent()
        with mock.patch.object(bounces, "ENOUGH", 1):
            bounces.apply(self.connection, [bounces.Report("hard", "ada@example.com", ("id-1",))])
        self.assertEqual(queue.paused(self.connection)["reason"], "too many bounces")


class WorkerTest(ToolTest):
    def test_round(self):
        value = settings(consent={"require_double_opt_in": True}, sync={"write_consent": True})
        job = worker.Worker(value, sample.Sample(), self.outbox)
        self.assertEqual(job.round(self.connection), [])
        self.assertEqual(self.one("SELECT COUNT(*) FROM contacts"), 50)
        self.assertEqual(worker.recall(self.connection, "worker")["value"], {"problems": []})
        self.assertEqual(worker.recall(self.connection, "sync")["value"]["saved"]["customers"], 50)

    def test_a_problem_does_not_stop_the_rest(self):
        shop = sample.Sample()
        shop.customers = mock.Mock(side_effect=ValueError("broken"))
        flow = insert(self.connection, "flows", name="F", state="live", definition={})
        version = queue.mails.snapshot(self.connection, self.mail())
        queue.enqueue(self.connection, self.contact(), "k", "flow", version, flow_id=flow)
        self.connection.commit()
        with mock.patch.object(flows, "start_runs"), self.assertLogs(worker.log, "ERROR"):
            problems = worker.Worker(self.settings, shop, self.outbox).round(self.connection)
        self.assertEqual(problems, ["sync: ValueError: broken"])
        self.assertEqual(len(self.outbox.mails), 1)

    def test_only_one_worker(self):
        value = settings(database={"host": SETTINGS.host, "port": SETTINGS.port, "user": SETTINGS.user})
        password = __import__("os").environ["TEST_DATABASE_PASSWORD"]
        with worker.database.lock(self.connection, "worker"):
            with self.assertRaises(worker.database.DatabaseError):
                worker.run(value, password, sample.Sample(), threading.Event(), once=True)
        self.assertEqual(worker.run(value, password, sample.Sample(), threading.Event(), once=True), [])
