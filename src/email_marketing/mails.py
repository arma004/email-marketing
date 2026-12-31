"""Puts a mail together: the right language, the data of the contact, products and links."""

from __future__ import annotations

import hashlib
from datetime import timezone
from typing import Any
from urllib.parse import urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

from pymysql.connections import Connection

from email_marketing import render, tokens
from email_marketing.database import execute, from_json, insert, now, row, rows, to_json
from email_marketing.render import Look, Rendered, RenderError
from email_marketing.settings import Settings
from email_marketing.texts import texts


def pick_language(content: dict[str, Any], wanted: str | None, fallback: str) -> str:
    """The language of the contact if the mail has it, then the default, then whatever exists."""
    if not content:
        raise RenderError("The mail is empty")
    for language in (wanted, (wanted or "")[:2].lower(), fallback):
        if language and language in content:
            return language
    return sorted(content)[0]


def snapshot(connection: Connection, mail_id: int) -> int:
    """Freezes the current content of a mail, so that it stays known what was really sent."""
    mail = row(connection, "SELECT id, kind, content FROM mails WHERE id = %s", mail_id)
    if mail is None:
        raise RenderError("The mail does not exist any more")
    return snapshot_content(connection, mail["kind"], from_json(mail["content"]), mail["id"])


def snapshot_content(connection: Connection, kind: str, content: dict[str, Any], mail_id: int | None = None) -> int:
    text = to_json(content)
    digest = hashlib.sha256(f"{mail_id}\n{kind}\n{text}".encode()).hexdigest()
    execute(
        connection,
        "INSERT INTO mail_versions (mail_id, content_hash, kind, content) VALUES (%s, %s, %s, %s)"
        " ON DUPLICATE KEY UPDATE content_hash = content_hash",
        mail_id,
        digest,
        kind,
        text,
    )
    return row(connection, "SELECT id FROM mail_versions WHERE content_hash = %s", digest)["id"]


def look(settings: Settings, language: str) -> Look:
    return Look(
        shop_name=settings.shop.name,
        shop_url=settings.shop.url,
        postal_address=settings.sender.postal_address,
        design=settings.design,
        texts=texts(language, settings.shop.name),
    )


class Coupons(dict):
    """{{ coupon.WELCOME }} takes a code from the pool WELCOME. A contact always gets the same one."""

    def __init__(self, connection: Connection | None, contact_id: int | None) -> None:
        super().__init__()
        self.connection, self.contact_id = connection, contact_id

    def __missing__(self, pool: str) -> str:
        if self.connection is None or self.contact_id is None:
            return "SAMPLE-CODE"
        given = "SELECT code FROM coupons WHERE pool = %s AND contact_id = %s"
        found = row(self.connection, given, pool, self.contact_id)
        if not found:
            execute(
                self.connection,
                "UPDATE coupons SET contact_id = %s, given_at = %s WHERE pool = %s AND contact_id IS NULL"
                " AND given_at IS NULL ORDER BY id LIMIT 1",
                self.contact_id,
                now(),
                pool,
            )
            found = row(self.connection, given, pool, self.contact_id)
        if not found:
            raise RenderError(f"There are no codes left in the pool {pool}")
        self[pool] = found["code"]
        return found["code"]


def values(
    connection: Connection | None,
    settings: Settings,
    contact: dict[str, Any],
    context: dict[str, Any] | None = None,
    message_id: int | None = None,
) -> dict[str, Any]:
    """Everything that a mail can show."""
    base = settings.web.public_url
    person = tokens.create("contact", [contact["id"], message_id])
    context = context or {}
    today = now().replace(tzinfo=timezone.utc).astimezone(ZoneInfo(settings.shop.timezone))
    return {
        "first_name": contact.get("first_name"),
        "last_name": contact.get("last_name"),
        "email": contact["email"],
        "language": contact.get("language"),
        "country": contact.get("country"),
        "properties": from_json(contact.get("properties")),
        "shop": {
            "name": settings.shop.name,
            "url": settings.shop.url,
            "address": settings.sender.postal_address,
        },
        "event": context.get("event") or {},
        "order": _with_products(connection, context.get("order") or {}),
        "checkout": _with_products(connection, context.get("checkout") or {}),
        "coupon": Coupons(connection if contact["id"] else None, contact["id"] or None),
        "year": today.year,
        "today": today.strftime("%Y-%m-%d"),
        "unsubscribe_url": f"{base}/u/{person}",
        "preferences_url": f"{base}/p/{person}",
        "browser_url": f"{base}/b/{tokens.create('view', message_id)}" if message_id else base,
        "confirm_url": f"{base}/confirm/{context['confirm']}" if context.get("confirm") else base,
    }


def _known_products(connection: Connection, items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    numbers = [str(item["product_id"]) for item in items if item.get("product_id")]
    if not numbers:
        return {}
    marks = ", ".join(["%s"] * len(numbers))
    found = rows(
        connection, f"SELECT external_id, url, image_url FROM products WHERE external_id IN ({marks})", *numbers
    )
    return {product["external_id"]: product for product in found}


def _with_products(connection: Connection | None, part: dict[str, Any]) -> dict[str, Any]:
    """Adds picture and address to every product, for mails that list them in their own HTML."""
    items = part.get("items")
    if connection is None or not items:
        return part
    known = _known_products(connection, items)
    complete = []
    for item in items:
        product = known.get(str(item.get("product_id")), {})
        complete.append(
            {**item, "image_url": item.get("image_url") or product.get("image_url"), "url": product.get("url")}
        )
    return {**part, "items": complete}


SAMPLE_CONTACT = {
    "id": 0,
    "email": "ada@example.com",
    "first_name": "Ada",
    "last_name": "Berg",
    "language": "en",
    "country": "DE",
    "properties": None,
}


def products(connection: Connection, contact_id: int | None, context: dict[str, Any], block: dict[str, Any]) -> list:
    """The products of a product block."""
    source, count = block.get("source", "bestsellers"), render.number(block.get("count"), 3, 1, 12)
    columns = "p.external_id, p.title, p.url, p.image_url, p.price, p.currency"
    if source in ("order", "checkout"):
        items = (context.get(source) or {}).get("items") or []
        known = _known_products(connection, items)
        result = []
        for item in items:
            product = known.get(str(item.get("product_id")), {})
            result.append(
                {
                    "title": item.get("title"),
                    "quantity": item.get("quantity"),
                    "price": item.get("unit_price"),
                    "currency": (context.get(source) or {}).get("currency"),
                    "image_url": item.get("image_url") or product.get("image_url"),
                    "url": product.get("url"),
                }
            )
        return result
    if source == "chosen":
        numbers = [str(number) for number in block.get("ids") or []][:12]
        if not numbers:
            return []
        marks = ", ".join(["%s"] * len(numbers))
        found = rows(
            connection, f"SELECT {columns} FROM products p WHERE p.active = 1 AND p.external_id IN ({marks})", *numbers
        )
        return sorted(found, key=lambda product: numbers.index(product["external_id"]))
    # Bestsellers of the last 90 days. Recommended leaves out what the contact already bought.
    bought = ""
    parameters: list[Any] = []
    if source == "recommended" and contact_id:
        bought = (
            " AND p.external_id NOT IN (SELECT i2.product_external_id FROM order_items i2 JOIN orders o2"
            " ON o2.id = i2.order_id WHERE o2.contact_id = %s AND i2.product_external_id IS NOT NULL)"
        )
        parameters.append(contact_id)
    return rows(
        connection,
        f"SELECT {columns}, (SELECT COALESCE(SUM(i.quantity), 0) FROM order_items i JOIN orders o ON o.id = i.order_id"
        " WHERE i.product_external_id = p.external_id AND o.placed_at > UTC_TIMESTAMP() - INTERVAL 90 DAY) AS sold"
        f" FROM products p WHERE p.active = 1 AND p.url IS NOT NULL{bought} ORDER BY sold DESC, p.id LIMIT %s",
        *parameters,
        count,
    )


def build(
    connection: Connection,
    settings: Settings,
    kind: str,
    content: dict[str, Any],
    contact: dict[str, Any],
    context: dict[str, Any] | None = None,
    message_id: int | None = None,
    marketing: bool = True,
    language: str | None = None,
) -> tuple[str, Rendered]:
    """Renders a mail for a contact. Returns the language as well."""
    language = pick_language(content, language or contact.get("language"), settings.shop.default_language)
    context = context or {}
    data = values(connection, settings, contact, context, message_id)
    result = render.render(
        kind,
        content[language],
        language,
        data,
        look(settings, language),
        marketing,
        lambda block: products(connection, contact["id"] or None, context, block),
    )
    return language, result


def track(settings: Settings, rendered: Rendered, message_id: int, medium: str, campaign: str) -> Rendered:
    """Adds the click counter to all links and, if wanted, the picture that counts opens."""
    base = settings.web.public_url
    own = urlsplit(base).netloc
    shop = urlsplit(settings.shop.url).netloc.removeprefix("www.")

    def change(url: str) -> str:
        parts = urlsplit(url)
        if parts.netloc == own:
            # Unsubscribing and confirming must work even if counting does not
            return url
        if settings.tracking.utm and parts.netloc.removeprefix("www.") == shop and "utm_source=" not in parts.query:
            extra = urlencode({"utm_source": "email", "utm_medium": medium, "utm_campaign": campaign})
            url = urlunsplit(parts._replace(query=f"{parts.query}&{extra}" if parts.query else extra))
        return f"{base}/c/{tokens.create('click', [message_id, url])}" if settings.tracking.clicks else url

    body = render.rewrite_links(rendered.html, change)
    if settings.tracking.opens:
        pixel = f'<img src="{base}/o/{tokens.create("open", message_id)}.gif" width="1" height="1" alt="">'
        end = body.lower().rfind("</body>")
        body = body[:end] + pixel + body[end:] if end >= 0 else body + pixel
    return Rendered(rendered.subject, rendered.preheader, body, rendered.text)


def create(connection: Connection, name: str, content: dict[str, Any], kind: str = "blocks", **more: Any) -> int:
    return insert(connection, "mails", name=name[:191], kind=kind, content=content, **more)
