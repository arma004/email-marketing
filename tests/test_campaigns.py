from datetime import timedelta
from unittest import mock

from db import CONTENT, ToolTest

from email_marketing import campaigns, contacts, reports, tokens, tracking
from email_marketing.campaigns import CampaignError
from email_marketing.database import execute, insert, now, row
from email_marketing.tokens import TokenError

BROWSER = "Mozilla/5.0 (Macintosh)"


class CampaignTest(ToolTest):
    def campaign(self, **values):
        data = {"name": "News", "audience": {"include": [{"type": "all"}]}, "mail_id": self.mail(), **values}
        number = insert(self.connection, "campaigns", **data)
        self.connection.commit()
        return number

    def get(self, number):
        return row(self.connection, "SELECT * FROM campaigns WHERE id = %s", number)

    def work(self):
        campaigns.work(self.connection, self.settings)
        return self.send()

    def test_from_draft_to_sent(self):
        self.contact("ada")
        self.contact("ben", state="unsubscribed")
        number = self.campaign()
        self.assertEqual(campaigns.check(self.connection, self.settings, self.get(number)), 1)
        campaigns.schedule(self.connection, self.settings, number, None, 1)
        self.assertEqual(self.work().sent, 1)
        self.contact("late")
        self.assertEqual(self.work().sent, 0)
        self.assertEqual(self.get(number)["state"], "sent")
        with self.assertRaises(CampaignError):
            campaigns.schedule(self.connection, self.settings, number, None, 1)

    def test_the_sent_version_stays(self):
        self.contact("ada")
        number = self.campaign()
        campaigns.schedule(self.connection, self.settings, number, None, 1)
        campaigns.work(self.connection, self.settings)
        execute(self.connection, """UPDATE mails SET content = '{"en": {"subject": "Changed", "blocks": []}}'""")
        self.send()
        self.assertEqual(self.outbox.mails[0].message["Subject"], "Hi you")

    def test_later(self):
        self.contact("ada")
        number = self.campaign()
        campaigns.schedule(self.connection, self.settings, number, now() + timedelta(hours=1), 1)
        self.assertEqual(self.work().sent, 0)
        campaigns.cancel(self.connection, number)
        self.assertEqual(self.get(number)["state"], "draft")
        with self.assertRaises(CampaignError):
            campaigns.schedule(self.connection, self.settings, number, now() - timedelta(hours=1), 1)

    def test_cancel_while_sending(self):
        for name in "abc":
            self.contact(name)
        number = self.campaign()
        campaigns.schedule(self.connection, self.settings, number, None, 3)
        campaigns.work(self.connection, self.settings)
        campaigns.cancel(self.connection, number)
        self.connection.commit()
        self.assertEqual(self.send().sent, 0)
        self.assertEqual(self.get(number)["state"], "cancelled")

    def test_obstacles(self):
        empty = self.campaign()
        with self.assertRaises(CampaignError):
            campaigns.check(self.connection, self.settings, self.get(empty))
        for name in range(30):
            self.contact(f"p{name}")
        broken = self.mail({"en": {"subject": "{{ x", "blocks": []}})
        for values in ({"mail_id": None}, {"mail_id": broken}, {"mail_b_id": self.mail(), "ab_percent": 1}):
            with self.subTest(values), self.assertRaises(CampaignError):
                campaigns.check(self.connection, self.settings, self.get(self.campaign(**values)))
        # The author confirmed 5 recipients, meanwhile there are 30
        with self.assertRaises(CampaignError):
            campaigns.schedule(self.connection, self.settings, self.campaign(), None, 5)

    def test_two_versions(self):
        for name in range(200):
            self.contact(f"p{name}")
        second = {"en": {**CONTENT["en"], "subject": "Version B"}}
        number = self.campaign(mail_b_id=self.mail(second), ab_percent=40)
        campaigns.schedule(self.connection, self.settings, number, None, 200)
        tested = self.work().sent
        self.assertTrue(50 < tested < 110, tested)
        self.assertEqual(self.work().sent, 0)
        execute(self.connection, "UPDATE messages SET clicked_at = UTC_TIMESTAMP() WHERE variant = 'b'")
        execute(self.connection, "UPDATE messages SET sent_at = sent_at - INTERVAL 5 HOUR")
        self.assertEqual(self.work().sent, 200 - tested)
        done = self.get(number)
        self.assertEqual((done["ab_winner"], done["ab_clear"]), ("b", 1))
        self.work()
        self.assertEqual(self.get(number)["state"], "sent")
        self.assertEqual(self.one("SELECT COUNT(DISTINCT contact_id) FROM messages"), 200)
        self.assertEqual(self.outbox.mails[-1].message["Subject"], "Version B")

    def test_chance(self):
        self.assertLess(campaigns.chance(50, 1000, 90, 1000), 0.01)
        self.assertGreater(campaigns.chance(50, 1000, 55, 1000), 0.5)
        self.assertEqual(campaigns.chance(1, 10, 5, 10), 1.0)

    def click(self, hours_later=1, agent=BROWSER):
        html = self.outbox.html()
        token = html.split("/c/")[1].split('"')[0]
        later = now() + timedelta(hours=hours_later)
        with mock.patch.object(tracking, "now", lambda: later):
            return tracking.click(self.connection, token, agent)

    def test_clicks_and_revenue(self):
        ada, ben = self.contact("ada"), self.contact("ben")
        link = '<a href="https://shop.example.com/tea?a=1&amp;b=2">Tea</a>'
        number = self.campaign(mail_id=self.mail({"en": {"subject": "x", "blocks": [{"type": "text", "text": link}]}}))
        campaigns.schedule(self.connection, self.settings, number, None, 2)
        self.work()
        url = self.click(agent="BarracudaScanner/1.0")
        self.assertEqual(
            url, "https://shop.example.com?utm_source=email&utm_medium=campaign&utm_campaign=News"
        )
        self.assertEqual(self.one("SELECT COUNT(clicked_at) FROM messages"), 0)
        self.click(hours_later=0)
        self.assertEqual(self.one("SELECT COUNT(clicked_at) FROM messages"), 0)
        self.click()
        self.click()
        numbers = reports.campaign(self.connection, number)
        self.assertEqual((numbers["total"]["sent"], numbers["total"]["clicks"]), (2, 1))
        self.assertEqual(numbers["links"][0]["clicks"], 2)

        clicked = self.one("SELECT contact_id FROM messages WHERE clicked_at IS NOT NULL")
        other = ben if clicked == ada else ada
        self.order(clicked, "50", refunded="20")
        self.order(clicked, "70", paid=0)
        self.order(clicked, "80", days=1)
        self.order(other, "90")
        self.assertEqual(tracking.attribute(self.connection, self.settings), 1)
        self.assertEqual(tracking.attribute(self.connection, self.settings), 0)
        total = reports.campaign(self.connection, number)["total"]
        self.assertEqual((total["orders"], {k: float(v) for k, v in total["revenue"].items()}), (1, {"EUR": 30.0}))
        overview = reports.overview(self.connection)
        self.assertEqual(overview["days"][-1]["sent"], 2)
        self.assertEqual(float(overview["shop_revenue"]["EUR"]), 200.0)

    def test_changed_links_lead_nowhere(self):
        token = tokens.create("click", [1, "https://shop.example.com"])
        for wrong in (token[:-2] + "xx", "", tokens.create("open", 1)):
            with self.subTest(wrong), self.assertRaises(TokenError):
                tracking.click(self.connection, wrong, BROWSER)

    def test_opens_are_only_measured_on_request(self):
        self.contact("ada")
        campaigns.schedule(self.connection, self.settings, self.campaign(), None, 1)
        self.work()
        self.assertNotIn("/o/", self.outbox.html())

    def test_deleted_contacts_disappear_from_the_queue(self):
        ada = self.contact("ada")
        campaigns.schedule(self.connection, self.settings, self.campaign(), None, 1)
        campaigns.work(self.connection, self.settings)
        contacts.withdraw(self.connection, ada, "test")
        self.connection.commit()
        self.assertEqual(self.send().sent, 0)
