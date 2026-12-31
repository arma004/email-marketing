"""Signing up, confirming and unsubscribing."""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from pymysql.connections import Connection

from email_marketing import contacts, events, mails, queue, tokens
from email_marketing.database import execute, from_json, row, rows
from email_marketing.settings import Settings
from email_marketing.texts import TEXTS, texts
from email_marketing.tokens import TokenError

CONFIRM_SECONDS = 14 * 24 * 3600


def confirmation_mail(settings: Settings) -> dict[str, Any]:
    """The mail that asks for the confirmation. It must not contain any advertising."""
    content = {}
    for language in dict.fromkeys([settings.shop.default_language, *settings.shop.languages]):
        words = texts(language, settings.shop.name)
        if language[:2] not in TEXTS and language != settings.shop.default_language:
            continue
        content[language] = {
            "subject": words["confirm_subject"],
            "preheader": words["confirm_text"],
            "blocks": [
                {"type": "heading", "text": words["confirm_heading"], "align": "center"},
                {"type": "text", "text": f"<p>{words['confirm_text']}</p>", "align": "center"},
                {"type": "button", "text": words["confirm_button"], "url": "{{ confirm_url }}"},
                {"type": "text", "text": f"<p>{words['confirm_ignore']}</p>", "size": 13, "align": "center"},
            ],
        }
    return content


def request(
    connection: Connection,
    settings: Settings,
    email: str,
    source: str,
    wording: str,
    language: str | None = None,
    first_name: str | None = None,
    list_id: int | None = None,
) -> str:
    """Somebody typed an address into a form. Nothing is certain yet, so a mail asks for a confirmation.

    Returns what happened. The visitor must not learn it, otherwise a form would tell who is a customer.
    """
    email = contacts.normalize(email)
    if contacts.is_undeliverable(connection, email):
        return "blocked"
    known = row(connection, "SELECT id FROM contacts WHERE email = %s", email)
    if known and contacts.may_receive_marketing(connection, known["id"], True):
        if list_id:
            contacts.join(connection, list_id, known["id"])
        return "already subscribed"
    if known:
        recent = row(
            connection,
            "SELECT COALESCE(SUM(created_at > UTC_TIMESTAMP() - INTERVAL 10 MINUTE), 0) AS now, COUNT(*) AS day"
            " FROM messages WHERE contact_id = %s AND kind = 'confirmation'"
            " AND created_at > UTC_TIMESTAMP() - INTERVAL 1 DAY",
            known["id"],
        )
        # Otherwise anybody could flood a foreign mailbox with our mails
        if recent["now"] >= 1 or recent["day"] >= 3:
            return "too often"
        contact_id = known["id"]
    else:
        # A foreign name must not get into the data of a known contact, so it is only taken for new ones
        contact_id = contacts.save(connection, email, first_name=(first_name or "")[:100], language=language)
    contacts.record_consent(
        connection, contact_id, contacts.PENDING, source, datetime.now(timezone.utc), wording=wording
    )
    token = tokens.create_timed("confirm", {"c": contact_id, "s": source, "l": list_id, "w": wording[:1000]})
    version = mails.snapshot_content(connection, "blocks", confirmation_mail(settings))
    queue.enqueue(
        connection,
        contact_id,
        f"confirm:{secrets.token_hex(8)}",
        "confirmation",
        version,
        context={"confirm": token},
        language=language,
    )
    return "confirmation planned"


def confirm(connection: Connection, token: str) -> dict[str, Any]:
    """The click in the confirmation mail. Only now the consent counts."""
    data = tokens.read_timed("confirm", token, CONFIRM_SECONDS)
    contact = row(connection, "SELECT * FROM contacts WHERE id = %s", data["c"])
    if contact is None:
        raise TokenError
    if contacts.may_receive_marketing(connection, contact["id"], True):
        return contact
    if contact["consent_state"] == contacts.UNSUBSCRIBED:
        # An old confirmation link must not undo a later withdrawal
        raise TokenError
    contacts.allow_again(connection, contact["email"])
    contacts.record_consent(
        connection,
        contact["id"],
        contacts.SUBSCRIBED,
        data["s"],
        datetime.now(timezone.utc),
        double_opt_in=True,
        wording=data["w"],
    )
    if data["l"] and row(connection, "SELECT 1 FROM lists WHERE id = %s", data["l"]):
        contacts.join(connection, data["l"], contact["id"])
    events.record(connection, contact["id"], "signup_confirmed", "signup", properties={"source": data["s"]})
    contacts.write_back(connection, contact["id"])
    return contact


def person(connection: Connection, token: str) -> tuple[dict[str, Any], int | None]:
    """The contact behind a link in a mail, and the mail itself."""
    contact_id, message_id = tokens.read("contact", token)
    contact = row(connection, "SELECT * FROM contacts WHERE id = %s", contact_id)
    if contact is None:
        raise TokenError
    return contact, message_id


def unsubscribe(connection: Connection, token: str) -> dict[str, Any]:
    contact, message_id = person(connection, token)
    if message_id:
        execute(
            connection,
            "UPDATE messages SET unsubscribed_at = COALESCE(unsubscribed_at, UTC_TIMESTAMP())"
            " WHERE id = %s AND contact_id = %s",
            message_id,
            contact["id"],
        )
    contacts.withdraw(connection, contact["id"], "unsubscribe link")
    return contact


def write_back(connection: Connection, source: str, connector: Any, limit: int = 100) -> int:
    """Tells the shop about signups and withdrawals, so that both sides know the same."""
    written = 0
    for entry in rows(
        connection,
        "SELECT o.contact_id, o.attempts, s.external_id, c.consent_state, c.consent_at, c.double_opt_in"
        " FROM consent_outbox o JOIN contacts c ON c.id = o.contact_id"
        " LEFT JOIN contact_sources s ON s.contact_id = c.id AND s.source = %s"
        " WHERE o.next_at <= UTC_TIMESTAMP() ORDER BY o.next_at LIMIT %s",
        source,
        limit,
    ):
        done = True
        if entry["external_id"] and entry["consent_state"] and entry["consent_at"]:
            moment = events.aware(entry["consent_at"])
            done = connector.write_consent(
                entry["external_id"], entry["consent_state"], moment, bool(entry["double_opt_in"])
            )
        if done:
            execute(connection, "DELETE FROM consent_outbox WHERE contact_id = %s", entry["contact_id"])
            written += 1
        elif entry["attempts"] >= 8:
            execute(connection, "DELETE FROM consent_outbox WHERE contact_id = %s", entry["contact_id"])
        else:
            wait = timedelta(minutes=5 * 2 ** entry["attempts"])
            execute(
                connection,
                "UPDATE consent_outbox SET attempts = attempts + 1, next_at = UTC_TIMESTAMP() + INTERVAL %s SECOND"
                " WHERE contact_id = %s",
                int(wait.total_seconds()),
                entry["contact_id"],
            )
        connection.commit()
    return written


# Forms


DEFAULT_FORM = {
    "style": "popup",
    "delay_seconds": 8,
    "ask_first_name": True,
    "texts": {},
}


def form_texts(settings: Settings, form: dict[str, Any], language: str | None) -> dict[str, str]:
    """The texts of a form in a language. Own texts replace the built in ones."""
    words = texts(language, settings.shop.name)
    own = (from_json(form["settings"]).get("texts") or {}).get((language or "")[:2]) or {}
    result = {
        "title": words["signup_page"],
        "text": "",
        "consent": words["signup_consent"],
        "button": words["signup"],
        "email": words["email"],
        "first_name": words["first_name"],
        "done": words["signup_done"],
        "invalid": words["signup_invalid"],
        "missing": words["signup_consent_missing"],
        "later": words["signup_later"],
        "privacy": words["privacy"],
        "close": words["close"],
    }
    return {**result, **{name: str(text) for name, text in own.items() if text and name in result}}
