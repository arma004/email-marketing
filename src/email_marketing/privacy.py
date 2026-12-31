"""What people can demand about their data: a copy, or the deletion. And what is deleted anyway."""

from __future__ import annotations

from typing import Any

from pymysql.connections import Connection

from email_marketing import contacts
from email_marketing.database import execute, from_json, row, rows
from email_marketing.settings import Settings


def export(connection: Connection, contact_id: int) -> dict[str, Any] | None:
    """Everything that is stored about a person, in a form that a computer can read."""
    contact = row(connection, "SELECT * FROM contacts WHERE id = %s", contact_id)
    if contact is None:
        return None
    contact["properties"] = from_json(contact["properties"])
    by_contact = {
        "sources": "SELECT source, external_id FROM contact_sources WHERE contact_id = %s",
        "consent": "SELECT state, double_opt_in, source, wording, happened_at, recorded_at FROM consent_log"
        " WHERE contact_id = %s ORDER BY id",
        "lists": "SELECT l.name, m.joined_at FROM list_members m JOIN lists l ON l.id = m.list_id"
        " WHERE m.contact_id = %s",
        "mails": "SELECT kind, state, language, created_at, sent_at, opened_at, clicked_at, bounced_at, complained_at,"
        " unsubscribed_at FROM messages WHERE contact_id = %s ORDER BY id",
        "events": "SELECT type, source, happened_at, properties FROM events WHERE contact_id = %s ORDER BY id",
        "flows": "SELECT f.name, r.state, r.started_at, r.finished_at FROM flow_runs r JOIN flows f"
        " ON f.id = r.flow_id WHERE r.contact_id = %s ORDER BY r.id",
        "checkouts": "SELECT started_at, completed_at, total, currency, items FROM checkouts WHERE contact_id = %s",
        "coupons": "SELECT pool, code, given_at FROM coupons WHERE contact_id = %s",
    }
    result = {"contact": contact}
    for name, sql in by_contact.items():
        result[name] = rows(connection, sql, contact_id)
        for entry in result[name]:
            for column in ("properties", "items"):
                if column in entry:
                    entry[column] = from_json(entry[column])
    result["orders"] = rows(
        connection,
        "SELECT id, number, placed_at, paid, cancelled_at, total, refunded, currency FROM orders"
        " WHERE contact_id = %s ORDER BY placed_at",
        contact_id,
    )
    for order in result["orders"]:
        order["items"] = rows(
            connection,
            "SELECT title, variant, quantity, unit_price FROM order_items WHERE order_id = %s",
            order.pop("id"),
        )
    return result


def erase(connection: Connection, contact_id: int) -> bool:
    """Deletes a person. Only a hash of the address stays, so that no import brings the person back.

    Orders stay for the revenue numbers, but without any link to the person.
    """
    contact = row(connection, "SELECT email FROM contacts WHERE id = %s FOR UPDATE", contact_id)
    if contact is None:
        return False
    # Replaces a weaker reason. A spam complaint or a dead address must not become mailable by a deletion.
    contacts.suppress(connection, contact["email"], "deleted")
    execute(
        connection,
        "UPDATE suppressions SET reason = 'deleted' WHERE email_hash = %s",
        contacts.email_hash(contact["email"]),
    )
    execute(
        connection,
        "UPDATE orders SET contact_id = NULL, number = '', message_id = NULL WHERE contact_id = %s",
        contact_id,
    )
    # A used code must not be given to somebody else
    execute(connection, "UPDATE coupons SET contact_id = NULL WHERE contact_id = %s", contact_id)
    execute(connection, "DELETE FROM contacts WHERE id = %s", contact_id)
    return True


def clean_up(connection: Connection, settings: Settings) -> dict[str, int]:
    """Deletes what is not needed any more. Runs once a day."""
    days = settings.privacy
    statements = {
        # Somebody typed the address into a form, but nobody ever confirmed it
        "unconfirmed signups": (
            "DELETE FROM contacts WHERE consent_state = 'pending' AND consent_at < UTC_TIMESTAMP() - INTERVAL %s DAY"
            " AND NOT EXISTS (SELECT 1 FROM orders o WHERE o.contact_id = contacts.id)"
            " AND NOT EXISTS (SELECT 1 FROM contact_sources s WHERE s.contact_id = contacts.id)",
            days.delete_unconfirmed_days,
        ),
        "events": (
            "DELETE FROM events WHERE happened_at < UTC_TIMESTAMP() - INTERVAL %s DAY",
            days.delete_history_days,
        ),
        "checkouts": (
            "DELETE FROM checkouts WHERE started_at < UTC_TIMESTAMP() - INTERVAL %s DAY",
            min(days.delete_history_days, 180),
        ),
        "finished runs": (
            "DELETE FROM flow_runs WHERE state <> 'active' AND finished_at < UTC_TIMESTAMP() - INTERVAL %s DAY",
            days.delete_history_days,
        ),
        "details of mails": (
            "UPDATE messages SET context = NULL WHERE context IS NOT NULL AND state <> 'queued'"
            " AND created_at < UTC_TIMESTAMP() - INTERVAL %s DAY",
            90,
        ),
        "logins": ("DELETE FROM sessions WHERE seen_at < UTC_TIMESTAMP() - INTERVAL %s DAY", 2),
        "log entries": ("DELETE FROM audit_log WHERE happened_at < UTC_TIMESTAMP() - INTERVAL %s DAY", 730),
    }
    result = {}
    for name, (sql, value) in statements.items():
        result[name] = execute(connection, sql, value)
        connection.commit()
    return result
