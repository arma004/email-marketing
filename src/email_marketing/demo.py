"""An invented past for the sample shop, so that every page of the administration has something to show."""

from __future__ import annotations

import random
import secrets
from datetime import timedelta
from typing import Any

from pymysql.connections import Connection

from email_marketing import contacts, events, flows, mails, presets, segments, signup
from email_marketing.database import from_json, insert, now, row, rows, update
from email_marketing.settings import Settings

_CAMPAIGNS = (
    # Days ago, share of clicks, English and German words
    (
        76,
        0.05,
        ("Autumn blend is back", "Roasted last week"),
        ("Die Herbstmischung ist zurück", "Letzte Woche geröstet"),
    ),
    (
        58,
        0.04,
        ("How to brew a better cup", "Three small changes"),
        ("So wird dein Kaffee besser", "Drei Kleinigkeiten"),
    ),
    (37, 0.09, ("Black Friday: 20 % on kettles", "Only until Monday"), ("20 % auf Wasserkessel", "Nur bis Montag")),
    (
        16,
        0.07,
        ("Gifts for tea people", "Arrive before the holidays"),
        ("Geschenke für Teetrinker", "Kommen pünktlich an"),
    ),
    (5, 0.06, ("A quiet start into the year", "New teas"), ("Ein ruhiger Start ins Jahr", "Neue Tees")),
)


class DemoError(Exception):
    """The database already holds real work."""


def _content(words: dict[str, tuple[str, str]], wanted: set[str]) -> dict[str, Any]:
    texts = {
        "en": (
            "<p>Hi {{ first_name | default('there') }},</p><p>this is an example of a newsletter.</p>",
            "To the shop",
        ),
        "de": ("<p>Hallo {{ first_name | default('') }},</p><p>so kann ein Newsletter aussehen.</p>", "Zum Shop"),
    }
    return {
        language: {
            "subject": subject,
            "preheader": preheader,
            "blocks": [
                {"type": "heading", "text": subject},
                {"type": "text", "text": texts[language][0]},
                {"type": "products", "source": "bestsellers", "count": 2},
                {"type": "button", "text": texts[language][1], "url": "{{ shop.url }}"},
            ],
        }
        for language, (subject, preheader) in words.items()
        if language in wanted
    }


def _sent(
    connection: Connection, chance: random.Random, people: list[int], clicks: float, shop: str, key: str, days: float,
    **message: Any,
) -> None:  # fmt: skip
    """Mails that were sent some days ago, with clicks, orders and withdrawals."""
    for contact in people:
        moment = now() - timedelta(days=days, minutes=chance.randint(0, 90))
        number = insert(
            connection, "messages", contact_id=contact, mail_key=key, state="sent", due_at=moment, sent_at=moment,
            **message,
        )  # fmt: skip
        fate = chance.random()
        if fate > 0.996:
            update(connection, "messages", number, unsubscribed_at=moment + timedelta(hours=1))
        elif fate > 0.99:
            update(connection, "messages", number, bounced_at=moment + timedelta(minutes=1))
        if fate > clicks * (1.35 if message.get("variant") == "b" else 1):
            continue
        clicked = min(moment + timedelta(minutes=chance.randint(5, 2000)), now())
        update(connection, "messages", number, clicked_at=clicked)
        url = shop + chance.choice(("/coffee", "/tea", "/kettle", ""))
        moment = events.aware(clicked)
        events.record(connection, contact, "mail_clicked", "demo", None, moment, {"url": url}, number, True)
        if chance.random() < 0.18:
            total = chance.choice(("14.00", "27.30", "49.00", "63.90"))
            insert(
                connection, "orders", source="demo", external_id=str(number), number=f"#D{number}", contact_id=contact,
                placed_at=clicked, paid=1, total=total, refunded=0, currency="EUR", message_id=number,
                attribution_checked=1,
            )  # fmt: skip


def create(connection: Connection, settings: Settings) -> int:
    """Fills an empty tool. Returns the number of invented mails."""
    for table in ("campaigns", "flows", "mails", "messages"):
        if row(connection, f"SELECT 1 FROM {table} LIMIT 1"):
            raise DemoError("The demo only works in an empty tool, and this one already has mails, campaigns or flows")
    chance = random.Random(1)
    shop = settings.shop.url.rstrip("/")
    wanted = {language[:2] for language in (settings.shop.default_language, *settings.shop.languages)} & {"en", "de"}
    wanted = wanted or {"en"}
    condition = contacts.mailable_condition(settings.consent.require_double_opt_in)
    people = [entry["id"] for entry in rows(connection, f"SELECT c.id FROM contacts c WHERE {condition}")]

    news = insert(connection, "lists", name="Newsletter")
    for contact in people:
        contacts.join(connection, news, contact)
    for name, preset in segments.PRESETS.items():
        insert(connection, "segments", name=name, description=preset["description"], definition=preset["definition"])
    insert(
        connection, "forms", name="Popup", public_id=secrets.token_hex(8), active=1, list_id=news, views=412,
        settings=signup.DEFAULT_FORM,
    )  # fmt: skip
    for number in range(200):
        insert(connection, "coupons", pool="WELCOME10", code=f"DEMO-{number:04d}-{chance.randrange(16**6):06X}")

    for days, clicks, english, german in _CAMPAIGNS:
        content = _content({"en": english, "de": german}, wanted)
        mail = mails.create(connection, english[0], content)
        more: dict[str, Any] = {"mail_id": mail, "version_a_id": mails.snapshot(connection, mail)}
        test = days == 37
        if test:
            for language, part in content.items():
                part["subject"] = {"en": "Kettles are cheaper until Monday", "de": "Wasserkessel im Angebot"}[language]
            second = mails.create(connection, f"{english[0]} (B)", content)
            more |= {
                "mail_b_id": second, "version_b_id": mails.snapshot(connection, second), "ab_percent": 100,
                "ab_winner": "b", "ab_clear": 0,
            }  # fmt: skip
        moment = now() - timedelta(days=days)
        campaign = insert(
            connection, "campaigns", name=english[0], state="sent", scheduled_at=moment, started_at=moment,
            enqueued_at=moment, finished_at=moment + timedelta(hours=2),
            audience={"include": [{"type": "list", "id": news}]}, **more,
        )  # fmt: skip
        chance.shuffle(people)
        parts = {"a": people[::2], "b": people[1::2]} if test else {"a": people}
        for variant, chosen in parts.items():
            _sent(
                connection, chance, chosen, clicks, shop, f"campaign:{campaign}", days, kind="campaign",
                campaign_id=campaign, variant=variant, version_id=more[f"version_{variant}_id"],
            )  # fmt: skip

    for key, share in (("welcome", 0.14), ("abandoned_checkout", 0.19), ("after_purchase", 0.08), ("win_back", 0.05)):
        flow = presets.create(connection, settings, key)
        definition = from_json(row(connection, "SELECT definition FROM flows WHERE id = %s", flow)["definition"])
        steps = [step for step in definition["steps"] if step["type"] == "mail"]
        for days in range(1, 88):
            for contact in chance.sample(people, min(len(people), chance.randint(0, 5))):
                step = chance.choice(steps)
                key_ = f"flow:{flow}:demo:{days}:{contact}"
                version = mails.snapshot(connection, step["mail_id"])
                _sent(
                    connection, chance, [contact], share, shop, key_, days, kind="flow", flow_id=flow,
                    step_id=step["id"], version_id=version,
                )  # fmt: skip
        if key in ("welcome", "abandoned_checkout"):
            flows.activate(connection, settings, flow)

    _draft(connection, news, wanted)
    connection.commit()
    return row(connection, "SELECT COUNT(*) AS number FROM messages")["number"]


def _draft(connection: Connection, news: int, wanted: set[str]) -> None:
    """A campaign that waits for the author."""
    words = {"en": ("Spring cleaning for your kitchen", "Draft"), "de": ("Frühjahrsputz für die Küche", "Entwurf")}
    mail = mails.create(connection, words["en"][0], _content(words, wanted))
    insert(
        connection, "campaigns", name=words["en"][0], mail_id=mail, audience={"include": [{"type": "list", "id": news}]}
    )
