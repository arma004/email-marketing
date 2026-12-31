"""Contacts, their consent and the suppression list.

The functions do not commit. That way the caller decides what belongs together.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from pymysql.connections import Connection

from email_marketing import events
from email_marketing.database import execute, now, row, to_utc
from email_marketing.settings import is_address

PENDING, SUBSCRIBED, UNSUBSCRIBED = "pending", "subscribed", "unsubscribed"
STATES = (PENDING, SUBSCRIBED, UNSUBSCRIBED)
_DETAILS = ("first_name", "last_name", "language", "country")


def normalize(email: str) -> str:
    """One spelling per address, so that a person exists only once."""
    email = email.strip().lower()
    if not is_address(email):
        raise ValueError("Not a mail address")
    return email


def email_hash(email: str) -> str:
    return hashlib.sha256(normalize(email).encode()).hexdigest()


def save(connection: Connection, email: str, properties: dict[str, Any] | None = None, **details: Any) -> int:
    """Creates or updates a contact and returns its id. Empty details never overwrite known ones."""
    unknown = set(details) - set(_DETAILS)
    if unknown:
        raise TypeError(f"Unknown details: {sorted(unknown)}")
    email = normalize(email)
    with connection.cursor() as cursor:
        cursor.execute("INSERT INTO contacts (email) VALUES (%s) ON DUPLICATE KEY UPDATE id = id", (email,))
        cursor.execute("SELECT * FROM contacts WHERE email = %s FOR UPDATE", (email,))
        contact = cursor.fetchone()
        changes = {name: value for name, value in details.items() if value and value != contact[name]}
        if properties:
            known = json.loads(contact["properties"] or "{}")
            if {**known, **properties} != known:
                changes["properties"] = json.dumps({**known, **properties}, ensure_ascii=False)
        if changes:
            columns = ", ".join(f"{name} = %s" for name in changes)
            cursor.execute(
                f"UPDATE contacts SET {columns}, updated_at = %s WHERE id = %s",
                (*changes.values(), now(), contact["id"]),
            )
    return contact["id"]


def link(connection: Connection, source: str, external_id: str, contact_id: int) -> None:
    """Remembers under which id a shop knows the contact."""
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO contact_sources (source, external_id, contact_id) VALUES (%s, %s, %s)"
            " ON DUPLICATE KEY UPDATE contact_id = VALUES(contact_id)",
            (source, external_id, contact_id),
        )


def record_consent(
    connection: Connection,
    contact_id: int,
    state: str,
    source: str,
    happened_at: datetime | None,
    double_opt_in: bool = False,
    wording: str | None = None,
) -> bool:
    """Logs a change of the consent and applies it if it is the latest one.

    happened_at is None when the source does not know the time. Such an entry counts once: a
    withdrawal is applied right away, a signup only if nothing else is known about the contact.
    Returns whether the consent of the contact changed.
    """
    if state not in STATES:
        raise ValueError(f"Unknown state: {state}")
    moment = to_utc(happened_at)
    if moment is not None:
        moment = min(moment, now())
    double_opt_in = double_opt_in and state == SUBSCRIBED
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT consent_state, consent_at, double_opt_in FROM contacts WHERE id = %s FOR UPDATE", (contact_id,)
        )
        contact = cursor.fetchone()
        if contact is None:
            raise ValueError("Unknown contact")
        cursor.execute(
            "SELECT 1 FROM consent_log WHERE contact_id = %s AND source = %s AND state = %s"
            " AND happened_at <=> %s AND double_opt_in >= %s LIMIT 1",
            (contact_id, source, state, moment, double_opt_in),
        )
        if cursor.fetchone():
            return False
        cursor.execute(
            "INSERT INTO consent_log (contact_id, state, double_opt_in, source, wording, happened_at)"
            " VALUES (%s, %s, %s, %s, %s, %s)",
            (contact_id, state, double_opt_in, source, wording, moment),
        )
        if not _applies(contact, state, moment):
            return False
        if state == UNSUBSCRIBED and moment is None:
            # The latest possible time, so that an older signup cannot win against it
            moment = now()
        if state == SUBSCRIBED and contact["consent_state"] == SUBSCRIBED:
            # A confirmation stays valid when the shop reports the same signup without it
            double_opt_in = double_opt_in or bool(contact["double_opt_in"])
        cursor.execute(
            "UPDATE contacts SET consent_state = %s, consent_at = %s, double_opt_in = %s, updated_at = %s"
            " WHERE id = %s",
            (state, moment, double_opt_in, now(), contact_id),
        )
    return True


def _applies(contact: dict[str, Any], state: str, moment: datetime | None) -> bool:
    current, current_at = contact["consent_state"], contact["consent_at"]
    if current is None:
        return True
    if state == PENDING and current == SUBSCRIBED:
        return False
    if moment is None:
        return state == UNSUBSCRIBED
    if current_at is None or moment > current_at:
        return True
    # At the same second, a withdrawal wins over a signup and a confirmation over the request for it
    order = {PENDING: 0, SUBSCRIBED: 1, UNSUBSCRIBED: 2}
    return moment == current_at and order[state] >= order[current]


def suppress(connection: Connection, email: str, reason: str) -> None:
    """Blocks an address for good. Only a hash is stored, so it still works after the contact is deleted."""
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO suppressions (email_hash, reason) VALUES (%s, %s)"
            # Only a withdrawal can be lifted again, so a more serious reason replaces it
            " ON DUPLICATE KEY UPDATE reason = IF(reason = 'unsubscribed', VALUES(reason), reason)",
            (email_hash(email), reason),
        )


def _suppression(connection: Connection, email: str) -> str | None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT reason FROM suppressions WHERE email_hash = %s", (email_hash(email),))
        row = cursor.fetchone()
    return row["reason"] if row else None


def is_suppressed(connection: Connection, email: str) -> bool:
    return _suppression(connection, email) is not None


def is_erased(connection: Connection, email: str) -> bool:
    """Whether the person asked for deletion. An import must not create such a contact again."""
    return _suppression(connection, email) == "deleted"


def is_undeliverable(connection: Connection, email: str) -> bool:
    """Not even the mail that confirms a signup may go to these addresses."""
    return _suppression(connection, email) not in (None, "unsubscribed", "deleted")


def allow_again(connection: Connection, email: str) -> None:
    """Lifts a block that the person asked for. Only after they confirmed a new signup by mail."""
    execute(
        connection,
        "DELETE FROM suppressions WHERE email_hash = %s AND reason IN ('unsubscribed', 'deleted')",
        email_hash(email),
    )


def withdraw(connection: Connection, contact_id: int, source: str) -> None:
    """The contact does not want any more marketing mail. Takes effect at once, for every future mail."""
    contact = row(connection, "SELECT email FROM contacts WHERE id = %s", contact_id)
    if contact is None:
        return
    record_consent(connection, contact_id, UNSUBSCRIBED, source, datetime.now(timezone.utc))
    suppress(connection, contact["email"], "unsubscribed")
    execute(
        connection,
        "UPDATE messages SET state = 'skipped', detail = 'no consent'"
        " WHERE contact_id = %s AND state = 'queued' AND kind IN ('campaign', 'flow')",
        contact_id,
    )
    execute(
        connection,
        "UPDATE flow_runs SET state = 'left', reason = 'unsubscribed', finished_at = %s"
        " WHERE contact_id = %s AND state = 'active'",
        now(),
        contact_id,
    )
    write_back(connection, contact_id)


def write_back(connection: Connection, contact_id: int) -> None:
    """Remembers that the shop has to learn about the new consent."""
    execute(
        connection,
        "INSERT INTO consent_outbox (contact_id) VALUES (%s)"
        " ON DUPLICATE KEY UPDATE attempts = 0, next_at = UTC_TIMESTAMP()",
        contact_id,
    )


def mailable_condition(require_double_opt_in: bool) -> str:
    """The one rule for who may receive marketing mail, as an SQL condition for contacts c."""
    confirmed = " AND c.double_opt_in = 1" if require_double_opt_in else ""
    return (
        f"c.consent_state = 'subscribed'{confirmed} AND NOT EXISTS"
        " (SELECT 1 FROM suppressions s WHERE s.email_hash = CONVERT(SHA2(c.email, 256) USING ascii) COLLATE ascii_bin)"
    )


def may_receive_marketing(connection: Connection, contact_id: int, require_double_opt_in: bool) -> bool:
    with connection.cursor() as cursor:
        cursor.execute(
            f"SELECT 1 FROM contacts c WHERE c.id = %s AND {mailable_condition(require_double_opt_in)}", (contact_id,)
        )
        return cursor.fetchone() is not None


def counts(connection: Connection, require_double_opt_in: bool) -> dict[str, int]:
    """Numbers for an overview, without any personal data."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT COUNT(*) AS contacts, COALESCE(SUM(consent_state = 'subscribed'), 0) AS subscribed,"
            " COALESCE(SUM(consent_state = 'subscribed' AND double_opt_in = 1), 0) AS confirmed,"
            " COALESCE(SUM(consent_state = 'unsubscribed'), 0) AS unsubscribed,"
            f" COALESCE(SUM({mailable_condition(require_double_opt_in)}), 0) AS mailable FROM contacts c"
        )
        result = {name: int(value) for name, value in cursor.fetchone().items()}
        cursor.execute("SELECT COUNT(*) AS number FROM suppressions")
        result["suppressed"] = cursor.fetchone()["number"]
    return result


# Lists


def join(connection: Connection, list_id: int, contact_id: int, joined_at: datetime | None = None) -> bool:
    """Adds a contact to a list. This says nothing about consent."""
    moment = to_utc(joined_at) or now()
    added = execute(
        connection,
        "INSERT INTO list_members (list_id, contact_id, joined_at) VALUES (%s, %s, %s)"
        " ON DUPLICATE KEY UPDATE list_members.list_id = list_members.list_id",
        list_id,
        contact_id,
        moment,
    )
    if added == 1:
        events.record(
            connection,
            contact_id,
            "list_joined",
            "lists",
            f"{list_id}:{contact_id}:{moment:%Y%m%d%H%M%S}",
            moment.replace(tzinfo=timezone.utc),
            {"list_id": list_id},
        )
    return added == 1


def leave(connection: Connection, list_id: int, contact_id: int) -> None:
    execute(connection, "DELETE FROM list_members WHERE list_id = %s AND contact_id = %s", list_id, contact_id)
