"""Flows to start with. They are created as drafts: read them, change the words, then switch them on."""

from __future__ import annotations

from typing import Any

from pymysql.connections import Connection

from email_marketing import mails
from email_marketing.database import insert
from email_marketing.settings import Settings

_HELLO = {
    "en": "<p>Hi {{ first_name | default('there') }},</p>",
    "de": "<p>Hallo{% if first_name %} {{ first_name }}{% endif %},</p>",
}


_LINK = "{{ checkout.url | default(shop.url) }}"


def _mail(name: str, blocks: list[dict[str, Any]] | None = None, **words: tuple[str, str, str, str, str]) -> dict:
    """words per language: subject, preheader, heading, text, button. blocks come before the button."""
    content = {}
    for language, (subject, preheader, heading, text, button) in words.items():
        content[language] = {
            "subject": subject,
            "preheader": preheader,
            "blocks": [
                {"type": "heading", "text": heading},
                {"type": "text", "text": _HELLO[language] + text},
                *(blocks or []),
                *([{"type": "button", "text": button, "url": _LINK}] if button else []),
            ],
        }
    return {"name": name, "content": content}


def _wait(number: str, amount: int, unit: str, **more: Any) -> dict[str, Any]:
    return {"id": number, "type": "wait", "amount": amount, "unit": unit, **more}


def _send(number: str, mail: str) -> dict[str, Any]:
    return {"id": number, "type": "mail", "mail": mail}


_BEST = [{"type": "products", "source": "bestsellers", "count": 4}]
_NEW = [{"type": "products", "source": "recommended", "count": 4}]
_CART = [{"type": "products", "source": "checkout", "count": 6}]

PRESETS: dict[str, dict[str, Any]] = {
    "welcome": {
        "name": "Welcome",
        "description": "Three mails after a confirmed signup. Ends with the first order.",
        "definition": {
            "trigger": {"type": "event", "event": "signup_confirmed"},
            "exit": ["order_placed"],
            "repeat": {"mode": "once"},
            "steps": [
                _send("hello", "hello"),
                _wait("pause-1", 2, "days", at="10:00"),
                _send("favourites", "favourites"),
                _wait("pause-2", 4, "days", at="10:00"),
                _send("help", "help"),
            ],
        },
        "mails": {
            "hello": _mail(
                "Welcome 1: Hello",
                en=(
                    "Welcome to {{ shop.name }}",
                    "Good to have you here",
                    "Welcome!",
                    "<p>thank you for signing up. From now on you hear from us when there is something worth"
                    " knowing, and only then.</p>",
                    "Visit the shop",
                ),
                de=(
                    "Willkommen bei {{ shop.name }}",
                    "Schön, dass du da bist",
                    "Willkommen!",
                    "<p>danke für deine Anmeldung. Ab jetzt hörst du von uns, wenn es etwas Wissenswertes gibt."
                    " Und nur dann.</p>",
                    "Zum Shop",
                ),
            ),
            "favourites": _mail(
                "Welcome 2: Favourites",
                _BEST,
                en=(
                    "What others like most",
                    "The favourites of our customers",
                    "Our favourites",
                    "<p>not sure where to start? These are the products that our customers buy most often.</p>",
                    "See everything",
                ),
                de=(
                    "Das mögen andere am liebsten",
                    "Die Lieblinge unserer Kunden",
                    "Unsere Lieblinge",
                    "<p>du weißt noch nicht, womit du anfangen sollst? Das kaufen unsere Kunden am häufigsten.</p>",
                    "Alles ansehen",
                ),
            ),
            "help": _mail(
                "Welcome 3: Questions",
                en=(
                    "Any questions?",
                    "Just reply to this mail",
                    "We are happy to help",
                    "<p>if anything is unclear, simply reply to this mail. A real person reads it.</p>",
                    "Visit the shop",
                ),
                de=(
                    "Hast du noch Fragen?",
                    "Antworte einfach auf diese E-Mail",
                    "Wir helfen dir gern",
                    "<p>wenn etwas unklar ist, antworte einfach auf diese E-Mail. Ein echter Mensch liest sie.</p>",
                    "Zum Shop",
                ),
            ),
        },
    },
    "abandoned_checkout": {
        "name": "Abandoned checkout",
        "description": "Two reminders for a started order. Ends as soon as the order is placed.",
        "definition": {
            "trigger": {"type": "event", "event": "checkout_started"},
            "exit": ["order_placed"],
            "repeat": {"mode": "days", "days": 7},
            "steps": [
                _wait("pause-1", 2, "hours"),
                _send("reminder", "reminder"),
                _wait("pause-2", 1, "days"),
                _send("last", "last"),
            ],
        },
        "mails": {
            "reminder": _mail(
                "Checkout 1: Reminder",
                _CART,
                en=(
                    "You left something behind",
                    "Your cart is still there",
                    "Still interested?",
                    "<p>your order is not finished yet. We kept your cart for you.</p>",
                    "Finish the order",
                ),
                de=(
                    "Du hast etwas vergessen",
                    "Dein Warenkorb ist noch da",
                    "Noch interessiert?",
                    "<p>deine Bestellung ist noch nicht abgeschlossen. Wir haben deinen Warenkorb aufgehoben.</p>",
                    "Bestellung abschließen",
                ),
            ),
            "last": _mail(
                "Checkout 2: Questions",
                _CART,
                en=(
                    "Can we help with your order?",
                    "Reply if something is unclear",
                    "Did something go wrong?",
                    "<p>if something did not work or is unclear, reply to this mail. Otherwise you can continue"
                    " here at any time. This is our last reminder.</p>",
                    "Continue the order",
                ),
                de=(
                    "Können wir dir bei der Bestellung helfen?",
                    "Antworte, wenn etwas unklar ist",
                    "Hat etwas nicht geklappt?",
                    "<p>wenn etwas nicht funktioniert hat oder unklar ist, antworte auf diese E-Mail. Sonst kannst du"
                    " hier jederzeit weitermachen. Das ist unsere letzte Erinnerung.</p>",
                    "Weiter zur Bestellung",
                ),
            ),
        },
    },
    "after_purchase": {
        "name": "After the first order",
        "description": "Says thank you and shows what fits, two weeks after the first order.",
        "definition": {
            "trigger": {"type": "event", "event": "order_placed"},
            "audience": {
                "match": "all",
                "groups": [{"match": "any", "rules": [{"type": "orders", "operator": "equals", "value": 1}]}],
            },
            "exit": ["order_refunded"],
            "repeat": {"mode": "once"},
            "steps": [_wait("pause", 14, "days", at="10:00"), _send("next", "next")],
        },
        "mails": {
            "next": _mail(
                "After the first order",
                _NEW,
                en=(
                    "Thank you for your first order",
                    "And a few ideas for the next one",
                    "Did everything work out?",
                    "<p>we hope you are happy with your order {{ order.number }}. If not, just reply. You might"
                    " like this as well:</p>",
                    "Visit the shop",
                ),
                de=(
                    "Danke für deine erste Bestellung",
                    "Und ein paar Ideen für die nächste",
                    "Hat alles geklappt?",
                    "<p>wir hoffen, du bist mit deiner Bestellung {{ order.number }} zufrieden. Wenn nicht, antworte"
                    " einfach. Das könnte dir auch gefallen:</p>",
                    "Zum Shop",
                ),
            )
        },
    },
    "win_back": {
        "name": "Win back",
        "description": "One mail to customers who have not ordered for half a year.",
        "definition": {
            "trigger": {"type": "event", "event": "order_placed"},
            "exit": ["order_placed"],
            "repeat": {"mode": "always"},
            "steps": [_wait("pause", 180, "days", at="10:00"), _send("again", "again")],
        },
        "mails": {
            "again": _mail(
                "Win back",
                _NEW,
                en=(
                    "It has been a while",
                    "See what is new",
                    "Good to see you again",
                    "<p>your last order was some time ago. Here is what other customers like at the moment:</p>",
                    "Visit the shop",
                ),
                de=(
                    "Lange nicht gesehen",
                    "Schau, was es Neues gibt",
                    "Schön, dich wiederzusehen",
                    "<p>deine letzte Bestellung ist eine Weile her. Das mögen andere Kunden gerade:</p>",
                    "Zum Shop",
                ),
            )
        },
    },
    "birthday": {
        "name": "Birthday",
        "description": "A greeting on the birthday. Needs the property birthday, for example 1990-05-17.",
        "definition": {
            "trigger": {"type": "date", "property": "birthday", "days": 0},
            "repeat": {"mode": "always"},
            "steps": [_send("greeting", "greeting")],
        },
        "mails": {
            "greeting": _mail(
                "Birthday",
                en=(
                    "Happy birthday{% if first_name %}, {{ first_name }}{% endif %}!",
                    "All the best from us",
                    "Happy birthday!",
                    "<p>we wish you a wonderful day.</p>",
                    "",
                ),
                de=(
                    "Alles Gute zum Geburtstag{% if first_name %}, {{ first_name }}{% endif %}!",
                    "Das Beste von uns",
                    "Alles Gute!",
                    "<p>wir wünschen dir einen wunderbaren Tag.</p>",
                    "",
                ),
            )
        },
    },
}


def create(connection: Connection, settings: Settings, key: str) -> int:
    """Creates the flow and its mails as a draft, in the languages of the shop. Returns the id of the flow."""
    preset = PRESETS[key]
    wanted = {language[:2] for language in (settings.shop.default_language, *settings.shop.languages)}
    numbers = {}
    for name, mail in preset["mails"].items():
        content = {language: text for language, text in mail["content"].items() if language in wanted}
        numbers[name] = mails.create(connection, mail["name"], content or {"en": mail["content"]["en"]})
    definition = {
        **preset["definition"],
        "steps": [
            {"id": step["id"], "type": "mail", "mail_id": numbers[step["mail"]]} if step["type"] == "mail" else step
            for step in preset["definition"]["steps"]
        ],
    }
    return insert(connection, "flows", name=preset["name"], preset=key, definition=definition)
