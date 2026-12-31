"""The only place that sends mail.

Every check happens right before sending, not when a mail is planned: consent can be withdrawn in
between. A mail is marked as "sending" before it is handed over. If the program stops at that
moment, the mail counts as unclear and is never sent again.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from pymysql.connections import Connection

from email_marketing import contacts, events, mails, tokens
from email_marketing.database import execute, from_json, now, row, to_json
from email_marketing.render import RenderError
from email_marketing.settings import Settings
from email_marketing.transport import Rejected, Unavailable, Unclear, compose, new_reference

MAX_ATTEMPTS = 4
MARKETING = ("campaign", "flow")

log = logging.getLogger(__name__)


@dataclass
class Result:
    sent: int = 0
    failed: int = 0
    skipped: int = 0
    delayed: int = 0
    unclear: int = 0
    stopped: str = ""
    problems: dict[str, int] = field(default_factory=dict)


def enqueue(
    connection: Connection,
    contact_id: int,
    key: str,
    kind: str,
    version_id: int,
    due_at: datetime | None = None,
    context: dict[str, Any] | None = None,
    **more: Any,
) -> bool:
    """Plans a mail. The same key never works twice for a contact. due_at is UTC without a time zone."""
    values = {
        "contact_id": contact_id,
        "mail_key": key,
        "kind": kind,
        "version_id": version_id,
        "due_at": due_at or now(),
        "context": to_json(context) if context else None,
        **more,
    }
    return (
        execute(
            connection,
            f"INSERT INTO messages ({', '.join(values)}) VALUES ({', '.join(['%s'] * len(values))})"
            " ON DUPLICATE KEY UPDATE mail_key = mail_key",
            *values.values(),
        )
        == 1
    )


# The switch that stops everything


def pause(connection: Connection, reason: str) -> None:
    value = to_json({"reason": reason, "since": now()})
    execute(
        connection,
        "INSERT INTO state (name, value) VALUES ('paused', %s) ON DUPLICATE KEY UPDATE value = value",
        value,
    )


def resume(connection: Connection) -> None:
    execute(connection, "DELETE FROM state WHERE name = 'paused'")


def paused(connection: Connection) -> dict[str, Any] | None:
    found = row(connection, "SELECT value FROM state WHERE name = 'paused'")
    return from_json(found["value"]) if found else None


def in_window(settings: Settings, moment: datetime) -> datetime:
    """The same time, or the next start of the sending window. Both in UTC without a time zone."""
    zone = ZoneInfo(settings.shop.timezone)
    local = moment.replace(tzinfo=timezone.utc).astimezone(zone)
    start = time.fromisoformat(settings.sending.window_start)
    end = time.fromisoformat(settings.sending.window_end)
    if start <= local.time() < end:
        return moment
    day = local.date() if local.time() < start else local.date() + timedelta(days=1)
    return datetime.combine(day, start, zone).astimezone(timezone.utc).replace(tzinfo=None)


def budget(connection: Connection, settings: Settings) -> int:
    """How many mails may still leave now."""
    counted = row(
        connection,
        "SELECT COALESCE(SUM(sent_at > UTC_TIMESTAMP() - INTERVAL 1 HOUR), 0) AS hour, COUNT(*) AS day"
        " FROM messages WHERE sent_at > UTC_TIMESTAMP() - INTERVAL 1 DAY",
    )
    sending = settings.sending
    return max(0, min(sending.max_per_hour - int(counted["hour"]), sending.max_per_day - counted["day"]))


def recover(connection: Connection) -> int:
    """After a crash. Only call this while no other worker can be sending."""
    number = execute(
        connection,
        "UPDATE messages SET state = 'unclear', detail = 'stopped while sending', sent_at = %s WHERE state = 'sending'",
        now(),
    )
    connection.commit()
    return number


def run(connection: Connection, settings: Settings, transport: Any, limit: int = 500) -> Result:
    """Sends what is due, as far as the limits allow."""
    result = Result()
    for _ in range(limit):
        connection.commit()
        if paused(connection):
            result.stopped = "paused"
            break
        if budget(connection, settings) < 1:
            result.stopped = "limit reached"
            break
        message = row(
            connection,
            "SELECT m.*, v.kind AS content_kind, v.content FROM messages m JOIN mail_versions v ON v.id = m.version_id"
            " WHERE m.state = 'queued' AND m.due_at <= %s"
            " ORDER BY m.kind = 'campaign', m.kind = 'flow', m.due_at, m.id LIMIT 1",
            now(),
        )
        if message is None:
            break
        try:
            _send(connection, settings, transport, message, result)
        except Unavailable as problem:
            result.stopped = f"provider not available: {problem}"
            log.warning("Sending stopped, %s", result.stopped)
            break
    connection.commit()
    return result


def _finish(
    connection: Connection, message: dict[str, Any], state: str, detail: str | None = None, **more: Any
) -> None:
    changes = {"state": state, "detail": detail, **more}
    execute(
        connection,
        f"UPDATE messages SET {', '.join(f'{name} = %s' for name in changes)} WHERE id = %s",
        *changes.values(),
        message["id"],
    )
    connection.commit()


def _obstacle(connection: Connection, settings: Settings, message: dict[str, Any], contact: dict[str, Any]) -> str:
    """The reason why a mail must not be sent, or nothing."""
    if settings.sending.test_mode and contact["email"] not in {
        address.lower() for address in settings.sending.test_recipients
    }:
        return "test mode"
    if message["kind"] in MARKETING:
        if not contacts.may_receive_marketing(connection, contact["id"], settings.consent.require_double_opt_in):
            return "no consent"
        if message["campaign_id"]:
            campaign = row(connection, "SELECT state FROM campaigns WHERE id = %s", message["campaign_id"])
            if campaign is None or campaign["state"] == "cancelled":
                return "campaign cancelled"
        if message["flow_id"]:
            flow = row(connection, "SELECT state FROM flows WHERE id = %s", message["flow_id"])
            if flow is None or flow["state"] == "draft":
                return "flow stopped"
        if not message["ignore_limit"]:
            recent = row(
                connection,
                "SELECT COUNT(*) AS number FROM messages WHERE contact_id = %s AND kind IN ('campaign', 'flow')"
                " AND sent_at > UTC_TIMESTAMP() - INTERVAL 7 DAY",
                contact["id"],
            )
            if recent["number"] >= settings.sending.max_per_contact_and_week:
                return "weekly limit"
    elif message["kind"] == "confirmation" and contacts.is_undeliverable(connection, contact["email"]):
        return "address blocked"
    return ""


def _send(
    connection: Connection, settings: Settings, transport: Any, message: dict[str, Any], result: Result
) -> None:
    contact = row(connection, "SELECT * FROM contacts WHERE id = %s", message["contact_id"])
    obstacle = _obstacle(connection, settings, message, contact)
    if obstacle:
        _finish(connection, message, "skipped", obstacle)
        result.skipped += 1
        result.problems[obstacle] = result.problems.get(obstacle, 0) + 1
        return
    if message["kind"] == "flow":
        later = in_window(settings, now())
        flow = row(connection, "SELECT state FROM flows WHERE id = %s", message["flow_id"])
        if flow["state"] == "paused":
            later = now() + timedelta(minutes=30)
        if later > now():
            _finish(connection, message, "queued", due_at=later)
            result.delayed += 1
            return
    marketing = message["kind"] != "confirmation"
    try:
        envelope, language = _build(connection, settings, message, contact, marketing)
    except (RenderError, Rejected) as problem:
        connection.rollback()
        _finish(connection, message, "failed", str(problem)[:500])
        result.failed += 1
        return
    # From here on the mail counts as possibly sent. This is saved before anything leaves.
    taken = execute(
        connection,
        "UPDATE messages SET state = 'sending', message_ref = %s, language = %s, attempts = attempts + 1"
        " WHERE id = %s AND state = 'queued'",
        envelope.reference,
        language,
        message["id"],
    )
    connection.commit()
    if not taken:
        return
    try:
        provider_id = transport.send(envelope)
    except Rejected as problem:
        attempts = message["attempts"] + 1
        if not problem.permanent and attempts < MAX_ATTEMPTS:
            wait = timedelta(minutes=15 * 4 ** (attempts - 1))
            _finish(connection, message, "queued", problem.code, due_at=now() + wait)
            result.delayed += 1
            return
        if problem.bad_address:
            contacts.suppress(connection, contact["email"], "hard_bounce")
        _finish(connection, message, "failed", problem.code)
        result.failed += 1
    except Unavailable as problem:
        _finish(connection, message, "queued", str(problem)[:500], attempts=message["attempts"])
        raise
    except Unclear as problem:
        _finish(connection, message, "unclear", str(problem)[:500], sent_at=now())
        result.unclear += 1
    else:
        if message["kind"] in MARKETING:
            key = str(message["id"])
            events.record(connection, contact["id"], "mail_received", "received", key, message_id=message["id"])
        _finish(connection, message, "sent", sent_at=now(), provider_id=provider_id or None)
        result.sent += 1


def _build(
    connection: Connection, settings: Settings, message: dict[str, Any], contact: dict[str, Any], marketing: bool
) -> tuple[Any, str]:
    language, rendered = mails.build(
        connection,
        settings,
        message["content_kind"],
        from_json(message["content"]),
        contact,
        from_json(message["context"]),
        message["id"],
        marketing,
        message["language"],
    )
    stream = "news"
    if message["kind"] in MARKETING:
        table = "campaigns" if message["campaign_id"] else "flows"
        number = message["campaign_id"] or message["flow_id"]
        name = row(connection, f"SELECT name FROM {table} WHERE id = %s", number)
        rendered = mails.track(settings, rendered, message["id"], message["kind"], name["name"] if name else "")
        stream = message["kind"]
    url = ""
    if marketing:
        url = f"{settings.web.public_url}/u/{tokens.create('contact', [contact['id'], message['id']])}"
    reference = new_reference(settings)
    return compose(settings, contact["email"], rendered, language, reference, url, stream), language


def view(connection: Connection, settings: Settings, message_id: int) -> str | None:
    """The mail as it was sent, for the link "view in browser"."""
    message = row(
        connection,
        "SELECT m.*, v.kind AS content_kind, v.content FROM messages m JOIN mail_versions v ON v.id = m.version_id"
        " WHERE m.id = %s",
        message_id,
    )
    if message is None:
        return None
    contact = row(connection, "SELECT * FROM contacts WHERE id = %s", message["contact_id"])
    _, rendered = mails.build(
        connection,
        settings,
        message["content_kind"],
        from_json(message["content"]),
        contact,
        from_json(message["context"]),
        message["id"],
        message["kind"] != "confirmation",
        message["language"],
    )
    return rendered.html
