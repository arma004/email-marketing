import ast
import base64
import hashlib
import hmac
import io
import json
import re
import time
from pathlib import Path
from unittest import mock

from db import ToolTest, connect, settings

import email_marketing
from email_marketing import (
    campaigns,
    contacts,
    demo,
    health,
    presets,
    reports,
    segments,
    signup,
    sync,
    tokens,
    web,
    worker,
)
from email_marketing.connectors import sample, shopify
from email_marketing.database import execute, insert, row
from email_marketing.web import RateLimit, admin, auth, public, remarks
from email_marketing.web.german import GERMAN

SOURCE = Path(email_marketing.__file__).parent
PASSWORD = "correct horse battery"


class WebTest(ToolTest):
    def setUp(self):
        super().setUp()
        self.start()

    def start(self, connector=None, **changes):
        self.settings = settings(**changes)
        self.app = web.create_app(self.settings, connect, connector or sample.Sample())
        self.app.testing = False
        self.client = self.app.test_client()
        for limit in (public.signups, public.lookups, admin.tries_by_visitor, admin.tries_by_account):
            limit._calls.clear()

    def fresh(self):
        """The connection of the test has to see what the pages saved."""
        self.connection.commit()


class PublicTest(WebTest):
    def test_pictures_and_withdrawals_have_no_limit(self):
        contact = self.contact()
        with mock.patch.object(public.lookups, "limit", 0):
            self.assertEqual(self.client.get(f"/u/{self.link(contact)}").status_code, 429)
            self.assertEqual(self.client.get(f"/media/{'0' * 32}.png").status_code, 404)
            self.assertEqual(self.client.get("/o/wrong.gif").status_code, 200)
            self.assertEqual(self.client.post(f"/u/{self.link(contact)}").status_code, 200)
        self.fresh()
        self.assertFalse(contacts.may_receive_marketing(self.connection, contact, True))

    def test_large_requests_are_refused_early(self):
        with mock.patch("waitress.serve") as run:
            web.serve(settings(web={"behind_proxy": True}), "", sample.Sample())
        self.assertLessEqual(run.call_args.kwargs["max_request_body_size"], 10 * 1024 * 1024)
        self.assertEqual(run.call_args.kwargs["trusted_proxy"], "127.0.0.1")

    def link(self, contact, message=None):
        return tokens.create("contact", [contact, message])

    def test_unsubscribe(self):
        ada = self.contact(language="de")
        link = f"/u/{self.link(ada)}"
        answer = self.client.get(link)
        self.assertIn("Abmelden", answer.text)
        self.fresh()
        self.assertTrue(contacts.may_receive_marketing(self.connection, ada, True))
        # The button of the mail program (RFC 8058)
        answer = self.client.post(link, data={"List-Unsubscribe": "One-Click"})
        self.assertEqual(answer.status_code, 200)
        self.fresh()
        self.assertFalse(contacts.may_receive_marketing(self.connection, ada, True))

    def test_wrong_links_tell_nothing(self):
        for path in ("/u/x", "/p/x", "/b/x", "/c/x", "/confirm/x", "/signup/x", "/media/../settings.toml", "/nothing"):
            with self.subTest(path):
                answer = self.client.get(path)
                self.assertEqual(answer.status_code, 404)
                self.assertNotIn("Traceback", answer.text)

    def test_preferences(self):
        ada = self.contact(first_name="Ada", language="en")
        link = f"/p/{self.link(ada)}"
        self.assertNotIn("ada@example.com", self.client.get(link).text)
        self.client.post(link, data={"first_name": "<b>Eve</b>", "language": "de"})
        self.assertIn("&lt;b&gt;Eve", self.client.get(link).text)
        self.fresh()
        self.assertEqual(self.one("SELECT language FROM contacts"), "de")

    def form(self, **values):
        number = insert(self.connection, "forms", name="F", public_id="a" * 16, settings=signup.DEFAULT_FORM, **values)
        self.connection.commit()
        return number

    def test_signup(self):
        self.form(active=1)
        origin = {"Origin": "https://www.shop.example.com"}
        data = {
            "email": "new@example.com",
            "consent": "on",
            "first_name": "Visit https://evil.example",
            "language": "de",
        }
        answer = self.client.post("/signup/" + "a" * 16, json=data, headers=origin)
        self.assertEqual(answer.json["state"], "done")
        self.assertEqual(answer.headers["Access-Control-Allow-Origin"], origin["Origin"])
        self.fresh()
        person = row(self.connection, "SELECT * FROM contacts")
        self.assertEqual((person["consent_state"], person["first_name"]), ("pending", None))
        self.assertIn("Einwilligung", self.one("SELECT wording FROM consent_log"))
        self.send()
        link = re.search(r"/confirm/[^\"]+", self.outbox.html())[0]
        self.assertEqual(self.client.get(link).status_code, 200)
        self.fresh()
        self.assertEqual(self.one("SELECT consent_state FROM contacts"), "pending")
        self.assertIn("bestätigt", self.client.post(link).text)
        self.fresh()
        self.assertEqual(self.one("SELECT consent_state FROM contacts"), "subscribed")

    def test_signup_answers(self):
        self.form(active=1)
        self.contact("ada")
        path = "/signup/" + "a" * 16
        good = {"consent": "1", "language": "en"}
        known = self.client.post(path, json={**good, "email": "ada@example.com"})
        unknown = self.client.post(path, json={**good, "email": "who@example.com"})
        self.assertEqual(known.text, unknown.text)
        for data, state in (
            ({**good, "email": "x"}, "invalid"),
            ({"email": "a@example.com"}, "missing"),
            ({**good, "email": "robot@example.com", "website": "x"}, "done"),
            ([], "invalid"),
        ):
            with self.subTest(data):
                self.assertEqual(self.client.post(path, json=data).json["state"], state)
        self.fresh()
        self.assertEqual(self.one("SELECT COUNT(*) FROM contacts WHERE email LIKE 'robot%%'"), 0)
        answers = [self.client.post(path, json={**good, "email": f"p{n}@example.com"}).status_code for n in range(9)]
        self.assertEqual(answers[-1], 429)
        foreign = self.client.post(path, json=good, headers={"Origin": "https://evil.example"})
        self.assertNotIn("Access-Control-Allow-Origin", foreign.headers)

    def test_form_script(self):
        number = self.form()
        path = f"/forms/{'a' * 16}.js"
        self.assertEqual(self.client.get(path).status_code, 404)
        texts = {**signup.DEFAULT_FORM, "texts": {"en": {"title": "</script><b>"}}}
        execute(self.connection, "UPDATE forms SET active = 1, settings = %s WHERE id = %s", json.dumps(texts), number)
        self.fresh()
        answer = self.client.get(path)
        self.assertNotIn("</script>", answer.text)
        self.assertNotIn("__FORM__", answer.text)
        self.assertIn("text/javascript", answer.content_type)
        self.client.post(f"/forms/{'a' * 16}/view")
        self.fresh()
        self.assertEqual(self.one("SELECT views FROM forms"), 1)

    def test_browser_view_and_click(self):
        self.contact(first_name="Ada")
        number = insert(
            self.connection, "campaigns", name="C", audience={"include": [{"type": "all"}]}, mail_id=self.mail()
        )
        campaigns.schedule(self.connection, self.settings, number, None, 1)
        campaigns.work(self.connection, self.settings)
        self.send()
        message = self.one("SELECT id FROM messages")
        answer = self.client.get(f"/b/{tokens.create('view', message)}")
        self.assertIn("Hello", answer.text)
        self.assertIn("sandbox", answer.headers["Content-Security-Policy"])
        link = re.search(r"/c/[^\"]+", self.outbox.html())[0]
        answer = self.client.get(link)
        self.assertEqual(answer.status_code, 302)
        self.assertTrue(answer.location.startswith("https://shop.example.com"))

    def test_api_events(self):
        key = "k" * 30
        head = {"Authorization": f"Bearer {key}"}
        data = {"email": "ada@example.com", "event": "review_wanted", "id": "7", "properties": {"stars": 5}}
        self.assertEqual(self.client.post("/api/events", json=data, headers=head).status_code, 404)
        with mock.patch.dict("os.environ", {"EMAIL_MARKETING_API_KEY": key}):
            self.assertEqual(self.client.post("/api/events", json=data).status_code, 403)
            self.assertEqual(self.client.post("/api/events", json=data, headers=head).json, {"saved": True})
            self.assertEqual(self.client.post("/api/events", json=data, headers=head).json, {"saved": False})
            for wrong in ({"event": "order_placed"}, {"email": "x"}, {"happened_at": "now"}, {"properties": []}):
                changed = {**data, **wrong, "id": "8"}
                if wrong == {"properties": []}:
                    changed["properties"] = [1]
                with self.subTest(wrong):
                    self.assertEqual(self.client.post("/api/events", json=changed, headers=head).status_code, 400)

    def test_shop_webhook(self):
        self.start(shopify.Shopify("example.myshopify.com"))
        self.assertEqual(self.client.post("/hooks/shop", data=b"{}").status_code, 403)
        with mock.patch.dict("os.environ", {"EMAIL_MARKETING_SHOPIFY_CLIENT_SECRET": "secret"}):
            self.assertEqual(self.client.post("/hooks/shop", data=b"{}").status_code, 403)
            signature = hmac.new(b"secret", b"{}", hashlib.sha256).digest()
            head = {"X-Shopify-Hmac-Sha256": base64.b64encode(signature).decode()}
            self.assertEqual(self.client.post("/hooks/shop", data=b"{}", headers=head).status_code, 200)
        self.fresh()
        self.assertIsNotNone(worker.recall(self.connection, "sync_wanted"))

    def test_mail_webhook(self):
        self.start(mail={"provider": "brevo"})
        self.contact()
        body = {"event": "spam", "email": "ada@example.com"}
        with mock.patch.dict("os.environ", {"EMAIL_MARKETING_WEBHOOK_SECRET": "s" * 30}):
            self.assertEqual(self.client.post(f"/hooks/mail/{'x' * 30}", json=body).status_code, 403)
            self.assertEqual(self.client.post(f"/hooks/mail/{'s' * 30}", json=body).status_code, 200)
        self.fresh()
        self.assertTrue(contacts.is_undeliverable(self.connection, "ada@example.com"))

    def test_headers_and_health(self):
        answer = self.client.get("/health")
        self.assertEqual(answer.status_code, 503)
        self.assertIn("default-src 'none'", answer.headers["Content-Security-Policy"])
        self.assertEqual(answer.headers["X-Content-Type-Options"], "nosniff")
        worker.remember(self.connection, "worker", {})
        self.fresh()
        self.assertEqual(self.client.get("/health").json, {"ok": True})

    def test_rate_limit(self):
        limit = RateLimit(2, 60, keys=2)
        self.assertEqual([limit.allow("a") for _ in range(3)], [True, True, False])
        limit.allow("b")
        limit.allow("c")
        self.assertEqual(len(limit._calls), 2)


class AdminTest(WebTest):
    def setUp(self):
        super().setUp()
        self.user("boss@example.com", "admin")

    def user(self, email, role, language="en"):
        number = insert(
            self.connection,
            "users",
            email=email,
            role=role,
            password_hash=auth.hash_password(PASSWORD),
            language=language,
        )
        self.connection.commit()
        return number

    def login(self, email="boss@example.com", password=PASSWORD, **more):
        return self.client.post("/admin/login", data={"email": email, "password": password, **more})

    def post(self, path, csrf=True, **data):
        token = {"csrf": self.csrf()} if csrf else {}
        answer = self.client.post(path, data={**token, **data})
        self.fresh()
        return answer

    def csrf(self):
        self.fresh()
        token = self.client.get_cookie("admin_session", path="/admin").value
        return self.one("SELECT csrf FROM sessions WHERE token_hash = %s", hashlib.sha256(token.encode()).hexdigest())

    def api(self, method, path, data):
        answer = self.client.open(path, method=method, json=data, headers={"X-CSRF-Token": self.csrf()})
        self.fresh()
        return answer

    def test_login(self):
        answer = self.client.get("/admin/contacts?q=x")
        self.assertIn("/admin/login?next=", answer.location)
        self.assertEqual(self.login(password="wrong").status_code, 401)
        self.assertEqual(self.login("who@example.com").status_code, 401)
        answer = self.login(next="/admin/contacts?q=x")
        self.assertEqual(answer.location, "/admin/contacts?q=x")
        cookie = answer.headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)
        self.assertNotIn(cookie.split("=")[1].split(";")[0], str(self.rows("SELECT * FROM sessions")))
        self.assertEqual(self.client.get("/admin/").status_code, 200)
        self.post("/admin/logout")
        self.assertEqual(self.client.get("/admin/").status_code, 302)

    def test_login_never_leads_to_another_website(self):
        for target in (
            "https://evil.example",
            "//evil.example",
            "/admin//evil.example",
            "/admin@evil.example",
            "\\\\evil",
        ):
            with self.subTest(target):
                self.assertEqual(self.login(next=target).location, "/admin/")

    def test_guessing_is_slowed_down(self):
        codes = [self.login(password="wrong").status_code for _ in range(9)]
        self.assertEqual(codes[-1], 429)
        self.assertEqual(self.login().status_code, 429)

    def test_second_factor(self):
        self.login()
        answer = self.post("/admin/account/totp/start", current=PASSWORD)
        secret = re.search(r"<code>([A-Z2-7]{32})</code>", answer.text)[1]
        sealed = re.search(r'name="sealed" value="([^"]+)"', answer.text)[1]
        step = int(time.time()) // 30
        self.post("/admin/account/totp", sealed=sealed, code=auth.totp(secret, step))
        self.fresh()
        self.assertNotIn(secret.encode(), self.one("SELECT totp_secret FROM users"))
        self.client.delete_cookie("admin_session", path="/admin")
        self.assertIn('name="code"', self.login().text)
        self.assertEqual(self.login(code="000000").status_code, 401)
        # The same code does not work a second time
        self.assertEqual(self.login(code=auth.totp(secret, step)).status_code, 401)
        self.assertEqual(self.login(code=auth.totp(secret, step + 1)).status_code, 302)

    def test_a_code_works_once_even_at_the_same_moment(self):
        secret, step = auth.new_totp_secret(), int(time.time()) // 30
        execute(self.connection, "UPDATE users SET totp_secret = %s", auth.lock_secret(secret))
        # Another request has used the code after this one had read the user
        with mock.patch.object(auth, "check_totp", return_value=step):
            self.assertTrue(auth.login(self.connection, "boss@example.com", PASSWORD, "1")[0])
            self.assertEqual(auth.login(self.connection, "boss@example.com", PASSWORD, "1"), (None, True))
        self.assertIsNone(auth.check_totp(secret, "\u0661\u0662\xe9"))

    def test_cookies_are_secure_outside_of_a_tunnel(self):
        for base, expected in (("http://localhost:8025", False), ("http://mail.example.com", True)):
            answer = self.client.post(
                "/admin/login", base_url=base, data={"email": "boss@example.com", "password": PASSWORD}
            )
            self.assertEqual("Secure" in answer.headers["Set-Cookie"], expected, base)
            self.assertIn("HttpOnly", answer.headers["Set-Cookie"])

    def test_totp_matches_the_standard(self):
        secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
        self.assertEqual(auth.totp(secret, 59 // 30), "287082")
        self.assertEqual(auth.totp(secret, 1111111109 // 30), "081804")

    def test_changes_need_the_token_and_the_own_page(self):
        self.login()
        self.assertEqual(self.post("/admin/lists", csrf=False, name="x").status_code, 403)
        token = self.csrf()
        for head in ({"Origin": "https://evil.example"}, {"Sec-Fetch-Site": "cross-site"}):
            with self.subTest(head):
                answer = self.client.post("/admin/lists", data={"name": "x", "csrf": token}, headers=head)
                self.assertEqual(answer.status_code, 403)
        self.assertEqual(self.post("/admin/lists", name="x").status_code, 302)

    def test_roles(self):
        self.user("eve@example.com", "viewer")
        self.user("ben@example.com", "editor")
        ada = self.contact()
        changing = [
            rule for rule in self.app.url_map.iter_rules()
            if rule.endpoint.startswith("admin.") and rule.methods & {"POST", "PUT"}
        ]  # fmt: skip
        own = {"do_login", "accept_invitation", "logout", "save_account", "save_password", "start_totp", "save_totp",
               "preview", "count_segment"}  # fmt: skip
        self.login("eve@example.com")
        self.assertEqual(self.client.get("/admin/contacts").status_code, 200)
        for rule in changing:
            if rule.endpoint.split(".")[1] in own:
                continue
            path = re.sub(r"<[^>]+>", "1", rule.rule)
            with self.subTest(path):
                method = "PUT" if "PUT" in rule.methods else "POST"
                self.assertEqual(self.api(method, path, {}).status_code, 403)
        self.client.delete_cookie("admin_session", path="/admin")
        self.login("ben@example.com")
        self.assertEqual(self.post("/admin/lists", name="x").status_code, 302)
        for path in ("/admin/users", "/admin/resume", f"/admin/contacts/{ada}/delete"):
            with self.subTest(path):
                self.assertEqual(self.post(path).status_code, 403)
        self.assertEqual(self.client.get(f"/admin/contacts/{ada}/export").status_code, 403)

    def test_every_page_needs_a_login(self):
        for rule in self.app.url_map.iter_rules():
            if not rule.endpoint.startswith("admin.") or rule.endpoint in admin.OPEN:
                continue
            path = re.sub(r"<[^>]+>", "1", rule.rule)
            for method in rule.methods - {"HEAD", "OPTIONS"}:
                with self.subTest(path, method=method):
                    answer = self.client.open(path, method=method)
                    self.assertIn(answer.status_code, (302, 401))
                    if answer.status_code == 302:
                        self.assertIn("/admin/login", answer.location)

    def test_invitation(self):
        self.login()
        page = self.post("/admin/users", email="new@example.com", role="editor").text
        link = re.search(r"/admin/invitation/[^<\s]+", page)[0]
        self.assertIn("new@example.com", self.client.get(link).text)
        self.assertEqual(self.client.post(link, data={"password": "short", "again": "short"}).status_code, 400)
        good = {"password": "another long secret", "again": "another long secret"}
        self.assertEqual(self.client.post(link, data=good).status_code, 302)
        self.assertEqual(self.client.post(link, data=good).status_code, 410)
        self.assertEqual(self.login("new@example.com", good["password"]).status_code, 302)

    def fill(self):
        """Some of everything, so that all pages have something to show."""
        ada = self.contact("ada", first_name="<script>alert(1)</script>", language="de", properties={"plan": "pro"})
        self.contact("ben")
        self.order(ada, "19.90", refunded="5")
        number = insert(
            self.connection, "campaigns", name="Sent", audience={"include": [{"type": "all"}]}, mail_id=self.mail()
        )
        campaigns.schedule(self.connection, self.settings, number, None, 2)
        campaigns.work(self.connection, self.settings)
        self.send()
        insert(self.connection, "campaigns", name="Draft", audience={"include": [{"type": "all"}]}, mail_id=self.mail())
        for key in presets.PRESETS:
            presets.create(self.connection, self.settings, key)
        for name, preset in segments.PRESETS.items():
            insert(self.connection, "segments", name=name, definition=preset["definition"])
        insert(self.connection, "lists", name="News")
        insert(self.connection, "coupons", pool="TEN", code="A")
        insert(self.connection, "forms", name="F", public_id="a" * 16, settings=signup.DEFAULT_FORM)
        self.connection.commit()
        return ada

    def test_all_pages_in_both_languages(self):
        self.fill()
        paths = [
            "/admin/",
            "/admin/?days=90",
            "/admin/settings",
            "/admin/account",
            "/admin/contacts?q=ada&state=mailable",
        ]
        for name in ("mails", "segments", "campaigns", "flows", "contacts", "forms"):
            paths.append(f"/admin/{name}")
            paths += [f"/admin/{name}/{e['id']}" for e in self.rows(f"SELECT id FROM {name}")]
        paths.append("/admin/coupons")
        self.login()
        for language in ("en", "de"):
            self.post("/admin/account", language=language)
            for path in paths:
                with self.subTest(path, language=language):
                    answer = self.client.get(path)
                    self.assertEqual(answer.status_code, 200)
                    self.assertNotIn("<script>alert(1)", answer.text)
                    self.assertNotRegex(answer.text, r'(?i)\son\w+="|\sstyle="|<script>')

    def test_dns_checks(self):
        self.login()
        answers = {"shop.example.com": ["v=spf1 -all"], "_dmarc.shop.example.com": [], "_dmarc.example.com": None}
        with mock.patch.object(health, "_texts", answers.get):
            page = self.client.get("/admin/settings?check=1").text
        self.assertIn("SPF record", page)

    def test_edit_a_mail(self):
        self.login()
        self.post("/admin/mails", name="News", kind="blocks")
        number = self.one("SELECT id FROM mails")
        content = {"en": {"subject": "Hi", "blocks": [{"type": "text", "text": "Hello {{ first_name }}"}]}}
        answer = self.api("PUT", f"/admin/mails/{number}", {"name": "New name", "content": content})
        self.assertEqual(answer.json, {"saved": True})
        content["en"]["subject"] = "{{ x"
        self.assertIn("problem", self.api("PUT", f"/admin/mails/{number}", {"content": content}).json)
        content["en"]["subject"] = "Hi"
        answer = self.api("POST", "/admin/preview", {"content": content, "language": "en"}).json
        page = self.client.get(answer["url"])
        self.assertIn("Hello Ada", page.text)
        self.assertIn("sandbox", page.headers["Content-Security-Policy"])
        self.api("PUT", f"/admin/mails/{number}", {"content": content})
        self.assertIn("problem", self.api("POST", f"/admin/mails/{number}/test", {"email": "x@example.com"}).json)
        self.assertIn("text", self.api("POST", f"/admin/mails/{number}/test", {}).json)
        self.fresh()
        self.send()
        self.assertEqual(self.outbox.mails[0].recipient, "boss@example.com")

    def test_edit_a_segment_and_a_flow(self):
        self.login()
        self.contact()
        self.post("/admin/segments", preset="Never bought")
        segment = self.one("SELECT id FROM segments")
        definition = {"match": "all", "groups": []}
        self.assertEqual(self.api("POST", "/admin/segments/count", {"definition": definition}).json["contacts"], 1)
        wrong = {"match": "all", "groups": [{"rules": [{"type": "x"}]}]}
        self.assertIn("problem", self.api("PUT", f"/admin/segments/{segment}", {"definition": wrong}).json)
        self.assertEqual(
            self.api("PUT", f"/admin/segments/{segment}", {"definition": definition}).json, {"saved": True}
        )
        self.post("/admin/flows", preset="welcome")
        flow = self.one("SELECT id FROM flows")
        self.assertEqual(self.post(f"/admin/flows/{flow}/start").status_code, 302)
        self.fresh()
        self.assertEqual(self.one("SELECT state FROM flows"), "live")
        steps = {"definition": {"trigger": {"type": "event", "event": "other"}, "steps": []}}
        self.assertIn("problem", self.api("PUT", f"/admin/flows/{flow}", steps).json)
        mail = self.one("SELECT MIN(id) FROM mails")
        self.post(f"/admin/mails/{mail}/delete")
        self.fresh()
        self.assertEqual(self.one("SELECT COUNT(*) FROM mails"), 3)

    def test_send_a_campaign(self):
        self.login()
        self.contact()
        self.post("/admin/campaigns", name="Spring")
        number = self.one("SELECT id FROM campaigns")
        path = f"/admin/campaigns/{number}"
        self.assertIn("Not ready yet", self.client.get(path).text)
        mail = self.mail()
        self.fresh()
        self.post(path, name="Spring", include="all", mail_id=str(mail))
        self.assertIn("1 contacts will get this mail", self.client.get(path).text)
        self.post(f"{path}/send", expected="1", when="")
        self.fresh()
        self.assertEqual(self.one("SELECT state FROM campaigns"), "scheduled")
        self.assertEqual(self.post(path, name="x").status_code, 409)
        self.post(f"{path}/cancel")
        self.fresh()
        self.assertEqual(self.one("SELECT state FROM campaigns"), "draft")

    def test_contacts(self):
        ada = self.fill()
        self.login()
        data = json.loads(self.client.get(f"/admin/contacts/{ada}/export").text)
        self.assertEqual(data["contact"]["email"], "ada@example.com")
        self.post(f"/admin/contacts/{ada}/delete", confirm="wrong")
        self.fresh()
        self.assertEqual(self.one("SELECT COUNT(*) FROM contacts WHERE id = %s", ada), 1)
        self.post(f"/admin/contacts/{ada}/delete", confirm="ada@example.com")
        self.fresh()
        self.assertEqual(self.one("SELECT COUNT(*) FROM contacts WHERE id = %s", ada), 0)
        self.assertNotIn("ada@example.com", str(self.rows("SELECT * FROM audit_log")))

    def test_pictures(self):
        self.login()
        token = {"X-CSRF-Token": self.csrf()}
        for content, code in ((b"<svg onload=alert(1)>", 400), (b"\x89PNG\r\n\x1a\n123", 200)):
            with (
                self.subTest(content),
                mock.patch.object(admin.pictures.Path, "write_bytes"),
                mock.patch.object(admin.pictures.Path, "mkdir"),
            ):
                file = {"file": (io.BytesIO(content), "../../evil.html")}
                answer = self.client.post("/admin/upload", data=file, headers=token)
                self.assertEqual(answer.status_code, code)
        self.assertRegex(answer.json["url"], r"/media/[0-9a-f]{32}\.png$")

    def test_coupons_and_forms(self):
        self.login()
        self.post("/admin/coupons", pool="ten", codes="A\nB\nA\n")
        self.post("/admin/coupons", pool="TEN", codes="B\nC")
        self.post("/admin/coupons", pool="; DROP", codes="B")
        self.fresh()
        self.assertEqual(self.one("SELECT COUNT(*) FROM coupons"), 3)
        self.post("/admin/forms", name="Popup")
        number = self.one("SELECT id FROM forms")
        self.post(f"/admin/forms/{number}", name="Popup", active="on", **{"en.title": "Hi", "en.button": "Sign up"})
        self.fresh()
        texts = json.loads(self.one("SELECT settings FROM forms"))["texts"]["en"]
        self.assertEqual((texts["title"], "button" in texts), ("Hi", False))

    def test_stop_and_continue(self):
        self.login()
        self.post("/admin/pause")
        self.assertIn("All sending is stopped", self.client.get("/admin/").text)
        self.post("/admin/resume")
        self.assertNotIn("All sending is stopped", self.client.get("/admin/").text)

    def test_change_password(self):
        self.login()
        new = "a completely new one"
        self.post("/admin/account/password", current="wrong", password=new, again=new)
        self.assertEqual(self.login(password=new).status_code, 401)
        self.post("/admin/account/password", current=PASSWORD, password=new, again=new)
        self.assertEqual(self.login(password=new).status_code, 302)


class DemoTest(ToolTest):
    def test_demo_fills_an_empty_tool_only(self):
        sync.run(self.connection, "sample", sample.Sample(40))
        self.assertGreater(demo.create(self.connection, self.settings), 30)
        self.assertGreater(reports.overview(self.connection, 90)["total"]["sent"], 30)
        self.assertEqual(self.one("SELECT COUNT(*) FROM messages WHERE state <> 'sent'"), 0)
        with self.assertRaises(demo.DemoError):
            demo.create(self.connection, self.settings)


class TranslationTest(ToolTest):
    migrated = False

    def test_remarks_of_an_import(self):
        def text(node):
            """The text of an f-string, with x for every value."""
            if isinstance(node, ast.JoinedStr):
                return "".join(part.value if isinstance(part, ast.Constant) else "x" for part in node.values)
            return node.value if isinstance(node, ast.Constant) else None

        found = 0
        for file in (SOURCE / "importers" / "klaviyo").glob("*.py"):
            for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
                if not isinstance(node, ast.Call) or not node.args or text(node.args[0]) is None:
                    continue
                function = ast.unparse(node.func)
                if function == "Untranslatable":
                    self.assertIn(text(node.args[0]), remarks.REASONS)
                elif function.endswith(("problems.append", "notes.append")):
                    line = text(node.args[0]).replace("A picture x:", "A picture is on another server:")
                    self.assertNotEqual(remarks.in_german(line), line)
                    found += 1
        self.assertGreater(found, 25)
        line = "Nobody fulfils this condition until you replace it: a (b) c (unknown metric)"
        self.assertTrue(remarks.in_german(line).endswith("ersetzt: a (b) c (unbekanntes Ereignis)"))

    def test_everything_is_translated(self):
        used = set()
        for file in [*(SOURCE / "web/templates/admin").glob("*.html"), *(SOURCE / "web/static").glob("*.js")]:
            for match in re.finditer(
                r"""(?<![\w.])_\(\s*("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')""", file.read_text(encoding="utf-8")
            ):
                used.add(ast.literal_eval(match[1]))
        for file in SOURCE.rglob("*.py"):
            for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant):
                    name = getattr(node.func, "id", getattr(node.func, "attr", ""))
                    if name in ("tr", "note", "AuthError", "CampaignError", "FlowError", "SegmentError"):
                        used.add(node.args[0].value)
        for name, preset in segments.PRESETS.items():
            used |= {name, preset["description"]}
        for preset in presets.PRESETS.values():
            used |= {preset["name"], preset["description"]}
        with mock.patch.object(health, "_texts", lambda name: []):
            for check in health.checks(None, self.settings):
                used |= {check["name"], check["help"]}
        self.assertGreater(len(used), 400)
        self.assertEqual(sorted(used - set(GERMAN)), [])
        for english, german in GERMAN.items():
            self.assertEqual(sorted(re.findall(r"{\w+}", english)), sorted(re.findall(r"{\w+}", german)), english)
