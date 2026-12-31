import unittest
from dataclasses import replace

from email_marketing import render
from email_marketing.render import Look, RenderError
from email_marketing.settings import Design
from email_marketing.texts import TEXTS, texts

LOOK = Look("Example Shop", "https://shop.example.com", "Example Street 1", Design(), texts("en", "Example Shop"))
VALUES = {
    "first_name": "Ada",
    "unsubscribe_url": "https://news.example.com/u/abc",
    "preferences_url": "https://news.example.com/p/abc",
}


def mail(*blocks, subject="Hello", **values):
    content = {"subject": subject, "blocks": list(blocks)}
    return render.render("blocks", content, "en", {**VALUES, **values}, LOOK)


class FillTest(unittest.TestCase):
    def test_default_also_replaces_empty_values(self):
        for value in (None, "", render.ChainableUndefined()):
            self.assertEqual(render.fill('Hi {{ name | default("there") }}', {"name": value}), "Hi there")
        self.assertEqual(render.fill("{{ event.a.b.c }}!", {}), "!")

    def test_values_are_escaped_only_in_html(self):
        self.assertEqual(render.fill("{{ x }}", {"x": "<b>&"}, as_html=True), "&lt;b&gt;&amp;")
        self.assertEqual(render.fill("{{ x }}", {"x": "<b>&"}), "<b>&")

    def test_mistakes_are_reported(self):
        for source in ("{{ name", "{% if %}", "{{ name | nothing }}", "{{ 1 / 0 }}"):
            with self.subTest(source), self.assertRaises(RenderError):
                render.fill(source, {})

    def test_sandbox(self):
        for source in (
            "{{ ''.__class__.__mro__ }}",
            "{{ x.__init__.__globals__ }}",
            "{{ 'a' * 1000000000 }}",
            "{{ 9 ** 999999999 }}",
            "{% for i in range(999999999) %}a{% endfor %}",
            "{{ self.__init__ }}",
        ):
            with self.subTest(source):
                try:
                    self.assertEqual(render.fill(source, {"x": LOOK}), "")
                except RenderError:
                    pass

    def test_money(self):
        self.assertEqual(render._money("1234.5", "EUR"), "1.234,50 €")
        self.assertEqual(render._money(9, "USD"), "9.00 USD")
        self.assertEqual(render._money(None), "")


class BlockTest(unittest.TestCase):
    def test_every_block(self):
        result = mail(
            {"type": "heading", "text": "Hi {{ first_name }}"},
            {"type": "text", "text": "<p>One <b>two</b> <a href='https://a.example.com/?a=1&b=2'>three</a></p>"},
            {"type": "image", "url": "https://a.example.com/x.png", "alt": 'A "cup"', "full": True},
            {"type": "button", "text": "Go", "url": "https://a.example.com/go"},
            {"type": "coupon", "code": "TEN", "note": "Until Sunday"},
            {"type": "divider"},
            {"type": "spacer", "height": 32},
            {"type": "columns", "left": [{"type": "text", "text": "L 32px"}], "right": [{"type": "text", "text": "R"}]},
            {"type": "social", "links": [{"name": "Photos", "url": "https://p.example.com"}]},
            {"type": "html", "html": "<b>raw {{ first_name }}</b>"},
        )
        for part in ("Hi Ada", "?a=1&amp;b=2", "A &#34;cup&#34;", "TEN", "Photos", "raw Ada", "height:32px", "L 32px"):
            self.assertIn(part, result.html.replace("&quot;", "&#34;"), part)
        self.assertIn("three (https://a.example.com/?a=1&b=2)", result.text)
        self.assertNotIn("<", result.text)

    def test_products(self):
        items = [
            {"title": "Tea <1>", "price": "7.5", "currency": "EUR", "url": "https://s.example.com/t", "quantity": 2},
            {"title": "Mug", "image_url": "javascript:alert(1)", "url": "javascript:alert(1)"},
            {"title": "Third"},
        ]
        content = {"subject": "x", "blocks": [{"type": "products", "count": 2, "button": "Buy"}]}
        result = render.render("blocks", content, "en", VALUES, LOOK, products=lambda block: items).html
        self.assertIn("2 × Tea &lt;1&gt;", result)
        self.assertIn("7,50 €", result)
        self.assertNotIn("javascript", result)
        self.assertNotIn("Third", result)

    def test_dangerous_content_is_removed(self):
        result = mail(
            {"type": "text", "text": "<script>alert(1)</script><p onclick='x' style='position:fixed;color:red'>ok</p>"},
            {"type": "text", "text": "<a href='javascript:alert(1)'>a</a><a href='{{ evil }}'>b</a>{{ name }}"},
            {"type": "button", "text": "x", "url": "{{ evil }}"},
            {"type": "image", "url": "http://a.example.com/x.png"},
            evil="javascript:alert(1)",
            name="<img src=x onerror=alert(1)>",
        ).html
        for part in ("<script", "onclick", "position", "javascript:", "<img src=x", "http://a.example.com"):
            self.assertNotIn(part, result)
        self.assertIn("color:red", result)

    def test_colors_and_numbers_cannot_break_out(self):
        result = mail({"type": "heading", "text": "x", "color": 'red" onload="x', "size": "1;x", "align": '"x'}).html
        self.assertNotIn("onload", result)
        self.assertIn("font-size:28px", result)

    def test_conditions(self):
        block = {"type": "text", "text": "secret", "if": "order.number"}
        self.assertNotIn("secret", mail(block).html)
        self.assertIn("secret", mail(block, order={"number": "1"}).html)

    def test_wrong_blocks(self):
        for block in ("x", {"type": "video"}, {}, {"type": "columns", "left": [{"type": "columns"}]}):
            with self.subTest(block), self.assertRaises(RenderError):
                mail(block)

    def test_contrast(self):
        self.assertEqual(render.contrast("#000000"), "#ffffff")
        self.assertEqual(render.contrast("#ffff00"), "#111827")


class MailTest(unittest.TestCase):
    def test_always_a_way_to_unsubscribe(self):
        for kind, content in (
            ("blocks", {"subject": "x", "blocks": []}),
            ("html", {"subject": "x", "html": "<html><body><p>Hi</p></BODY></html>"}),
            ("html", {"subject": "x", "html": "Hi", "text": "Hi"}),
        ):
            result = render.render(kind, content, "en", VALUES, LOOK)
            self.assertIn(VALUES["unsubscribe_url"], result.html)
            self.assertIn(VALUES["unsubscribe_url"], result.text)
            self.assertIn("Example Street 1", result.html)

    def test_own_unsubscribe_link_is_enough(self):
        content = {"subject": "x", "html": '<a href="{{ unsubscribe_url }}">Bye</a>'}
        result = render.render("html", content, "en", VALUES, LOOK).html
        self.assertEqual(result.count("/u/abc"), 1)

    def test_no_advertising_footer_in_service_mails(self):
        content = {"subject": "x", "blocks": []}
        self.assertNotIn("/u/abc", render.render("blocks", content, "en", VALUES, LOOK, marketing=False).html)

    def test_subject(self):
        self.assertEqual(mail(subject="Hi {{ x }}", x="A\r\nBcc: b@example.com").subject, "Hi A Bcc: b@example.com")
        with self.assertRaises(RenderError):
            mail(subject=" ")

    def test_preheader_is_hidden_from_the_text(self):
        content = {"subject": "x", "preheader": "Peek", "blocks": [{"type": "text", "text": "Body"}]}
        result = render.render(
            "blocks", content, "en", VALUES, replace(LOOK, design=Design(logo_url="https://a/l.png"))
        )
        self.assertIn("Peek", result.html)
        self.assertNotIn("Peek", result.text)
        self.assertTrue(result.text.startswith("Body"), result.text)

    def test_links(self):
        source = "<a class='x' href='https://a.example.com/?a=1&amp;b=2'>1</a><a href=\"mailto:a@example.com\">2</a>"
        found = []
        result = render.rewrite_links(source, lambda url: found.append(url) or "https://c.example.com/1?x&y")
        self.assertEqual(found, ["https://a.example.com/?a=1&b=2"])
        self.assertIn('href="https://c.example.com/1?x&amp;y"', result)
        self.assertIn("mailto:", result)

    def test_all_languages_have_all_texts(self):
        for language, entries in TEXTS.items():
            self.assertEqual(set(entries), set(TEXTS["en"]), language)
        self.assertEqual(texts("de-AT", "Laden")["unsubscribe"], "Abmelden")
        self.assertEqual(texts("fr", "Laden"), texts("en", "Laden"))


if __name__ == "__main__":
    unittest.main()
