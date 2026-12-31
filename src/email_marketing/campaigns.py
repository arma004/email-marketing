"""Newsletters: one mail to a chosen group, now or later, with an optional test of two versions."""

from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta
from typing import Any

from pymysql.connections import Connection

from email_marketing import mails, segments
from email_marketing.database import execute, from_json, now, row, rows, update
from email_marketing.render import RenderError
from email_marketing.segments import SegmentError
from email_marketing.settings import Settings

log = logging.getLogger(__name__)


class CampaignError(Exception):
    """The campaign cannot be sent like this. The message is shown to the author."""


def recipients(connection: Connection, settings: Settings, campaign: dict[str, Any]) -> int:
    """How many contacts would get the campaign now."""
    condition, values = segments.audience(
        connection, from_json(campaign["audience"]), settings.consent.require_double_opt_in
    )
    return row(connection, f"SELECT COUNT(*) AS number FROM contacts c WHERE {condition}", *values)["number"]


def check(connection: Connection, settings: Settings, campaign: dict[str, Any]) -> int:
    """Everything that must be right before a campaign may leave. Returns the number of recipients."""
    for number in filter(None, (campaign["mail_id"], campaign["mail_b_id"])):
        mail = row(connection, "SELECT name, kind, content FROM mails WHERE id = %s", number)
        content = from_json(mail["content"])
        for language in content or [None]:
            try:
                mails.build(connection, settings, mail["kind"], content, mails.SAMPLE_CONTACT, language=language)
            except RenderError as error:
                raise CampaignError(f"{mail['name']}: {error}") from None
    if not campaign["mail_id"]:
        raise CampaignError("No mail is chosen")
    if campaign["mail_b_id"] and not 2 <= campaign["ab_percent"] <= 100:
        raise CampaignError("The size of the test has to be between 2 and 100 percent")
    try:
        number = recipients(connection, settings, campaign)
    except SegmentError as error:
        raise CampaignError(str(error)) from None
    if number == 0:
        raise CampaignError("Nobody would receive this campaign")
    return number


def schedule(
    connection: Connection, settings: Settings, campaign_id: int, when: datetime | None, expected: int
) -> None:
    """Releases a campaign. expected is the number of recipients that the author saw and confirmed."""
    campaign = row(connection, "SELECT * FROM campaigns WHERE id = %s FOR UPDATE", campaign_id)
    if campaign is None or campaign["state"] != "draft":
        raise CampaignError("Only a draft can be sent")
    number = check(connection, settings, campaign)
    if number > max(expected * 1.1, expected + 10):
        raise CampaignError(f"There are more recipients than shown before ({number}). Please check again")
    if when is not None and when < now() - timedelta(minutes=5):
        raise CampaignError("The time is in the past")
    update(connection, "campaigns", campaign_id, state="scheduled", scheduled_at=when or now(), updated_at=now())


def cancel(connection: Connection, campaign_id: int) -> None:
    """Stops a campaign. What was sent already cannot be called back."""
    changed = execute(
        connection,
        "UPDATE campaigns SET state = IF(state = 'scheduled', 'draft', 'cancelled'), finished_at = %s"
        " WHERE id = %s AND state IN ('scheduled', 'sending')",
        now(),
        campaign_id,
    )
    if not changed:
        raise CampaignError("The campaign is not running")
    execute(
        connection,
        "UPDATE messages SET state = 'skipped', detail = 'campaign cancelled'"
        " WHERE campaign_id = %s AND state = 'queued'",
        campaign_id,
    )


def work(connection: Connection, settings: Settings) -> None:
    """Starts, continues and finishes campaigns. Called again and again by the worker."""
    due = "SELECT * FROM campaigns WHERE state = 'scheduled' AND scheduled_at <= %s ORDER BY scheduled_at"
    for campaign in rows(connection, due, now()):
        try:
            _start(connection, settings, campaign)
            connection.commit()
        except (SegmentError, RenderError, CampaignError) as error:
            connection.rollback()
            log.error("Campaign %s was not sent: %s", campaign["id"], error)
            execute(
                connection,
                "UPDATE campaigns SET state = 'draft', scheduled_at = NULL WHERE id = %s",
                campaign["id"],
            )
            connection.commit()
    for campaign in rows(connection, "SELECT * FROM campaigns WHERE state = 'sending'"):
        _continue(connection, campaign)
        connection.commit()


def _start(connection: Connection, settings: Settings, campaign: dict[str, Any]) -> None:
    check(connection, settings, campaign)
    condition, values = segments.audience(
        connection, from_json(campaign["audience"]), settings.consent.require_double_opt_in
    )
    number = campaign["id"]
    if campaign["mail_b_id"]:
        # The same contact always lands in the same part, also if the start is repeated
        chance = "CRC32(CONCAT(%s, '-', c.id, '-test'))"
        half = "IF(CRC32(CONCAT(%s, '-', c.id, '-half')) MOD 2 = 0, 'a', 'b')"
        part = f"IF({chance} MOD 100 < %s, {half}, 'rest')"
        values = [number, number, campaign["ab_percent"], number, *values]
    else:
        part = "'a'"
        values = [number, *values]
    execute(
        connection,
        "INSERT INTO campaign_recipients (campaign_id, contact_id, part)"
        f" SELECT %s, c.id, {part} FROM contacts c WHERE {condition}"
        " ON DUPLICATE KEY UPDATE part = campaign_recipients.part",
        *values,
    )
    versions = {"version_a_id": mails.snapshot(connection, campaign["mail_id"])}
    if campaign["mail_b_id"]:
        versions["version_b_id"] = mails.snapshot(connection, campaign["mail_b_id"])
    moment = now()
    update(connection, "campaigns", number, state="sending", started_at=moment, enqueued_at=moment, **versions)
    _enqueue(connection, campaign, "a", versions["version_a_id"], "a")
    if campaign["mail_b_id"]:
        _enqueue(connection, campaign, "b", versions["version_b_id"], "b")


def _enqueue(connection: Connection, campaign: dict[str, Any], part: str, version_id: int, variant: str) -> None:
    execute(
        connection,
        "INSERT INTO messages (contact_id, mail_key, kind, campaign_id, variant, version_id, ignore_limit, due_at)"
        " SELECT r.contact_id, %s, 'campaign', %s, %s, %s, %s, UTC_TIMESTAMP() FROM campaign_recipients r"
        " WHERE r.campaign_id = %s AND r.part = %s"
        " ON DUPLICATE KEY UPDATE messages.mail_key = messages.mail_key",
        f"campaign:{campaign['id']}",
        campaign["id"],
        variant,
        version_id,
        campaign["ignore_limit"],
        campaign["id"],
        part,
    )


def _continue(connection: Connection, campaign: dict[str, Any]) -> None:
    waiting = row(
        connection,
        "SELECT COUNT(*) AS number FROM messages WHERE campaign_id = %s AND state IN ('queued', 'sending')",
        campaign["id"],
    )
    if waiting["number"]:
        return
    if campaign["mail_b_id"] or campaign["version_b_id"]:
        rest = row(
            connection,
            "SELECT 1 FROM campaign_recipients WHERE campaign_id = %s AND part = 'rest' LIMIT 1",
            campaign["id"],
        )
        if campaign["ab_winner"] is None:
            last = row(
                connection, "SELECT MAX(sent_at) AS sent_at FROM messages WHERE campaign_id = %s", campaign["id"]
            )
            begin = last["sent_at"] or campaign["enqueued_at"]
            if begin + timedelta(hours=campaign["ab_hours"]) > now():
                return
            winner, clear = decide(connection, campaign)
            update(connection, "campaigns", campaign["id"], ab_winner=winner, ab_clear=clear)
            if rest:
                _enqueue(connection, campaign, "rest", campaign[f"version_{winner}_id"], winner)
                return
    update(connection, "campaigns", campaign["id"], state="sent", finished_at=now())


def decide(connection: Connection, campaign: dict[str, Any]) -> tuple[str, bool]:
    """The better version, and whether the difference is more than chance."""
    numbers = {}
    for variant in ("a", "b"):
        numbers[variant] = row(
            connection,
            "SELECT COUNT(sent_at) AS sent, COUNT(clicked_at) AS clicks, COUNT(opened_at) AS opens,"
            " COALESCE((SELECT SUM(o.total - o.refunded) FROM orders o JOIN messages om ON om.id = o.message_id"
            " WHERE om.campaign_id = %s AND om.variant = %s), 0) AS revenue"
            " FROM messages WHERE campaign_id = %s AND variant = %s",
            campaign["id"],
            variant,
            campaign["id"],
            variant,
        )
    a, b = numbers["a"], numbers["b"]
    metric = campaign["ab_metric"]
    rates = {name: float(part[metric]) / part["sent"] if part["sent"] else 0.0 for name, part in numbers.items()}
    winner = "b" if rates["b"] > rates["a"] else "a"
    if metric == "revenue":
        # A few large orders decide this one, so it is never called certain
        return winner, False
    return winner, chance(a[metric], a["sent"], b[metric], b["sent"]) < 0.05


def chance(hits_a: int, sent_a: int, hits_b: int, sent_b: int) -> float:
    """How likely such a difference would be without any real difference (two proportion z test)."""
    if min(sent_a, sent_b) == 0:
        return 1.0
    pooled = (hits_a + hits_b) / (sent_a + sent_b)
    spread = math.sqrt(pooled * (1 - pooled) * (1 / sent_a + 1 / sent_b))
    if spread == 0 or hits_a + hits_b < 10:
        return 1.0
    return math.erfc(abs(hits_a / sent_a - hits_b / sent_b) / spread / math.sqrt(2))
