import socket
import tempfile
import threading
from datetime import datetime, timedelta
from email import message_from_bytes, policy
from pathlib import Path
from unittest import mock

from db import ToolTest, settings

from email_marketing import contacts, mails, queue, transport
from email_marketing.database import execute, insert, now
from email_marketing.transport import Rejected, Unavailable, Unclear


class QueueTest(ToolTest):
    def plan(self, contact, key="k", kind="test", content=None, **more):
        version = mails.snapshot(self.connection, self.mail(content))
        added = queue.enqueue(self.connection, contact, key, kind, version, **more)
        self.connection.commit()
        return added

    def state(self):
        return [(m["state"], m["detail"]) for m in self.rows("SELECT state, detail FROM messages ORDER BY id")]

    def test_the_same_key_only_once(self):
        ada = self.contact()
        self.assertTrue(self.plan(ada))
        self.assertFalse(self.plan(ada))
        self.assertEqual(self.send().sent, 1)
        self.assertEqual(self.send().sent, 0)
        self.assertEqual(len(self.outbox.mails), 1)

    def test_headers(self):
        self.plan(self.contact(first_name="Ada\r\nBcc: evil@example.com"))
        self.send()
        message = message_from_bytes(self.outbox.mails[0].message.as_bytes(), policy=policy.default)
        self.assertEqual(message["To"], "ada@example.com")
        self.assertIsNone(message["Bcc"])
        self.assertEqual(message["Subject"], "Hi Ada Bcc: evil@example.com")
        self.assertRegex(message["List-Unsubscribe"], r"^<http://localhost:8025/u/\S+>$")
        self.assertEqual(message["List-Unsubscribe-Post"], "List-Unsubscribe=One-Click")
        self.assertIn("Example Street 1", message.get_body(("plain",)).get_content())
        for line in self.outbox.mails[0].message.as_bytes().split(b"\r\n"):
            self.assertLess(len(line), 998)

    def test_consent_is_checked_at_the_last_moment(self):
        campaign = insert(self.connection, "campaigns", name="C", audience={}, state="sending")
        people = [self.contact(name) for name in ("ada", "ben", "clara", "dora")]
        for person in people:
            self.plan(person, kind="campaign", campaign_id=campaign)
        contacts.suppress(self.connection, "ben@example.com", "complaint")
        execute(self.connection, "UPDATE contacts SET consent_state = 'unsubscribed' WHERE id = %s", people[2])
        execute(self.connection, "UPDATE contacts SET double_opt_in = 0 WHERE id = %s", people[3])
        self.assertEqual(self.send().sent, 1)
        self.assertEqual(self.outbox.mails[0].recipient, "ada@example.com")
        self.assertEqual(self.state()[1:], [("skipped", "no consent")] * 3)

    def test_test_mode_only_reaches_the_list(self):
        for name in ("ada", "ben"):
            self.plan(self.contact(name))
        result = self.send(settings=settings(sending={"test_mode": True, "test_recipients": ["Ben@example.com"]}))
        self.assertEqual((result.sent, result.problems), (1, {"test mode": 1}))
        self.assertEqual(self.outbox.mails[0].recipient, "ben@example.com")

    def test_limits(self):
        ada = self.contact()
        flow = insert(self.connection, "flows", name="F", state="live", definition={})
        for number in range(3):
            self.plan(ada, f"k{number}", kind="flow", flow_id=flow, ignore_limit=number == 2)
        limited = settings(sending={"max_per_contact_and_week": 1})
        self.assertEqual(self.send(settings=limited).sent, 2)
        self.assertIn(("skipped", "weekly limit"), self.state())
        for name in "abc":
            self.plan(self.contact(name))
        limited = settings(sending={"max_per_hour": 4})
        result = self.send(settings=limited)
        self.assertEqual((result.sent, result.stopped), (2, "limit reached"))

    def test_pause(self):
        self.plan(self.contact())
        queue.pause(self.connection, "test")
        self.assertEqual(self.send().stopped, "paused")
        self.assertEqual(queue.paused(self.connection)["reason"], "test")
        queue.resume(self.connection)
        self.assertEqual(self.send().sent, 1)

    def test_temporary_refusal_is_repeated_later(self):
        self.plan(self.contact())
        for attempt in range(queue.MAX_ATTEMPTS):
            self.outbox.fail = [Rejected("450", permanent=False)]
            self.send()
            self.assertEqual(self.state()[0][0], "queued" if attempt < queue.MAX_ATTEMPTS - 1 else "failed")
            execute(self.connection, "UPDATE messages SET due_at = UTC_TIMESTAMP()")
        self.assertFalse(contacts.is_suppressed(self.connection, "ada@example.com"))

    def test_dead_address_is_blocked(self):
        self.plan(self.contact())
        self.outbox.fail = [Rejected("550 5.1.1", permanent=True, bad_address=True)]
        self.assertEqual(self.send().failed, 1)
        self.assertTrue(contacts.is_undeliverable(self.connection, "ada@example.com"))

    def test_provider_down_loses_nothing(self):
        for name in ("ada", "ben"):
            self.plan(self.contact(name))
        self.outbox.fail = [Unavailable("down")]
        self.assertIn("down", self.send().stopped)
        self.assertEqual([state for state, _ in self.state()], ["queued", "queued"])
        self.assertEqual(self.send().sent, 2)

    def test_unclear_mails_are_never_sent_again(self):
        self.plan(self.contact())
        self.outbox.fail = [Unclear("lost")]
        self.assertEqual(self.send().unclear, 1)
        self.plan(self.contact("ben"))
        execute(self.connection, "UPDATE messages SET state = 'sending' WHERE state = 'queued'")
        self.assertEqual(queue.recover(self.connection), 1)
        self.assertEqual(self.send().sent, 0)
        self.assertEqual([state for state, _ in self.state()], ["unclear", "unclear"])

    def test_mistake_in_a_mail_stops_only_this_mail(self):
        self.plan(self.contact(), content={"en": {"subject": "{{ broken", "blocks": []}})
        self.plan(self.contact("ben"))
        result = self.send()
        self.assertEqual((result.failed, result.sent), (1, 1))

    def test_language(self):
        content = {
            "en": {"subject": "Hello", "blocks": []},
            "de": {"subject": "Hallo", "blocks": []},
        }
        for name, language in (("ada", "de-AT"), ("ben", "fr"), ("clara", None)):
            self.plan(self.contact(name, language=language), content=content)
        self.send()
        self.assertEqual([mail.message["Subject"] for mail in self.outbox.mails], ["Hallo", "Hello", "Hello"])
        self.assertIn("Abmelden", self.outbox.html(0))

    def test_window(self):
        day = settings(sending={"window_start": "08:00", "window_end": "21:00"})
        # Berlin is one hour ahead of UTC in winter and two in summer
        self.assertEqual(queue.in_window(day, datetime(2026, 1, 5, 7)), datetime(2026, 1, 5, 7))
        self.assertEqual(queue.in_window(day, datetime(2026, 1, 5, 5)), datetime(2026, 1, 5, 7))
        self.assertEqual(queue.in_window(day, datetime(2026, 7, 5, 19)), datetime(2026, 7, 6, 6))

    def test_flow_mail_waits_for_the_morning(self):
        flow = insert(self.connection, "flows", name="F", state="live", definition={})
        self.plan(self.contact(), kind="flow", flow_id=flow)
        with mock.patch.object(queue, "in_window", lambda settings, moment: moment + timedelta(hours=5)):
            self.assertEqual(self.send().delayed, 1)
        self.assertGreater(self.one("SELECT due_at FROM messages"), now())

    def test_coupons(self):
        for code in ("A1", "A2"):
            insert(self.connection, "coupons", pool="TEN", code=code)
        content = {"en": {"subject": "x", "blocks": [{"type": "coupon", "code": "{{ coupon.TEN }}"}]}}
        ada = self.contact()
        self.plan(ada, "1", content=content)
        self.plan(ada, "2", content=content)
        self.plan(self.contact("ben"), content=content)
        self.plan(self.contact("clara"), content=content)
        result = self.send()
        self.assertEqual((result.sent, result.failed), (3, 1))
        self.assertTrue("A1" in self.outbox.html(0) and "A1" in self.outbox.html(1) and "A2" in self.outbox.html(2))


def smtp_settings(port):
    mail = {"transport": "smtp", "host": "127.0.0.1", "port": port}
    return settings(mail=mail, web={"public_url": "https://news.example.com"})


class FakeServer(threading.Thread):
    """A mail server that answers what the test wants."""

    def __init__(self, answers):
        super().__init__(daemon=True)
        self.answers, self.lines = answers, []
        self.socket = socket.create_server(("127.0.0.1", 0))
        self.port = self.socket.getsockname()[1]

    def run(self):
        connection, _ = self.socket.accept()
        with connection, connection.makefile("rwb") as stream:

            def say(text):
                stream.write(text.encode() + b"\r\n")
                stream.flush()

            say("220 ready")
            data = False
            for line in stream:
                text = line.decode().rstrip()
                self.lines.append(text)
                if data:
                    if text == ".":
                        data = False
                        answer = self.answers.get("end", "250 2.0.0 Ok abcdef1234567890")
                        if answer == "hang up":
                            return
                        say(answer)
                    continue
                command = text.split(" ")[0].split(":")[0].upper()
                if command == "DATA":
                    data = True
                    say("354 go")
                elif command == "QUIT":
                    say("221 bye")
                    return
                else:
                    say(self.answers.get(command, "250 ok"))


class SmtpTest(ToolTest):
    def send_one(self, **answers):
        server = FakeServer(answers)
        server.start()
        options = smtp_settings(server.port)
        sender = transport.SmtpTransport(options, "")
        self.addCleanup(server.socket.close)
        self.contact()
        rendered = mails.render.Rendered("Grüße", "", "<p>.\r\n.</p>", ".\nHi")
        envelope = transport.compose(options, "ada@example.com", rendered, "en", transport.new_reference(options))
        with mock.patch("smtplib.SMTP.starttls"):
            try:
                return sender.send(envelope), server
            finally:
                sender.close()

    def test_sent(self):
        number, server = self.send_one()
        self.assertEqual(number, "abcdef1234567890")
        self.assertIn("rcpt to:<ada@example.com>", [line.lower() for line in server.lines])

    def test_answers(self):
        for answers, error, permanent, bad in (
            ({"RCPT": "550 5.1.1 no such user ada@example.com"}, Rejected, True, True),
            ({"RCPT": "550 5.7.1 not allowed"}, Rejected, True, False),
            ({"RCPT": "451 4.3.0 later"}, Rejected, False, False),
            ({"end": "554 5.6.0 no"}, Rejected, True, False),
            ({"MAIL": "530 5.7.0 login first"}, Unavailable, None, None),
            ({"end": "hang up"}, Unclear, None, None),
        ):
            with self.subTest(answers), self.assertRaises(error) as caught:
                self.send_one(**answers)
            if error is Rejected:
                self.assertEqual((caught.exception.permanent, caught.exception.bad_address), (permanent, bad))
                self.assertNotIn("ada", str(caught.exception))

    def test_encryption_is_not_optional(self):
        server = FakeServer({"STARTTLS": "502 no"})
        server.start()
        self.addCleanup(server.socket.close)
        options = smtp_settings(server.port)
        with self.assertRaises(Unavailable):
            transport.SmtpTransport(options, "secret")._connect()
        self.assertFalse([line for line in server.lines if "AUTH" in line.upper()])

    def test_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            rendered = mails.render.Rendered("x", "", "<p>x</p>", "x")
            envelope = transport.compose(self.settings, "ada@bücher.example", rendered, "en", "abc@example.com")
            transport.FileTransport(folder).send(envelope)
            (file,) = Path(folder).iterdir()
            self.assertIn(b"To: ada@xn--bcher-kva.example", file.read_bytes())
