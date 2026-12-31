"""Is everything running, and may the sender really send? For the start page and the settings."""

from __future__ import annotations

import os
from datetime import timedelta
from typing import Any

import dns.exception
import dns.resolver
from pymysql.connections import Connection

from email_marketing import queue, worker
from email_marketing.database import now, row
from email_marketing.settings import ENV_PREFIX, Settings


def state(connection: Connection, settings: Settings) -> dict[str, Any]:
    beat = worker.recall(connection, "worker")
    sync = worker.recall(connection, "sync")
    waiting = row(
        connection,
        "SELECT COALESCE(SUM(state = 'queued' AND due_at <= UTC_TIMESTAMP()), 0) AS waiting,"
        " COALESCE(SUM(state = 'unclear'), 0) AS unclear FROM messages",
    )
    return {
        "paused": queue.paused(connection),
        "worker_at": beat["at"] if beat else None,
        # A long first sync can take a while, so it only counts as stopped after half an hour
        "worker_ok": bool(beat and now() - beat["at"] < timedelta(minutes=30)),
        "problems": beat["value"].get("problems", []) if beat else [],
        "sync_at": sync["at"] if sync else None,
        "sync": sync["value"] if sync else {},
        "waiting": int(waiting["waiting"]),
        "unclear": int(waiting["unclear"]),
        "budget": queue.budget(connection, settings),
        "test_mode": settings.sending.test_mode,
    }


def _texts(name: str) -> list[str] | None:
    """The TXT records of a domain. None if the question could not be answered."""
    try:
        answer = dns.resolver.resolve(name, "TXT", lifetime=5)
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        return []
    except dns.exception.DNSException:
        return None
    return [b"".join(entry.strings).decode("utf-8", "replace") for entry in answer]


def checks(connection: Connection, settings: Settings) -> list[dict[str, Any]]:
    """ok is True, False, or None if it is unknown. The texts are translated on the page."""
    domain = settings.sender.address.rsplit("@", 1)[1]
    parent = ".".join(domain.split(".")[-2:])
    result = []

    def add(name: str, ok: bool | None, help_text: str) -> None:
        result.append({"name": name, "ok": ok, "help": help_text})

    spf = _texts(domain)
    add(
        "SPF record",
        None if spf is None else any(text.lower().startswith("v=spf1") for text in spf),
        "Says who may send mail for the domain. The mail provider shows the value that you need.",
    )
    dmarc = _texts(f"_dmarc.{domain}")
    if dmarc == [] and parent != domain:
        dmarc = _texts(f"_dmarc.{parent}")
    add(
        "DMARC record",
        None if dmarc is None else any(text.lower().startswith("v=dmarc1") for text in dmarc),
        "Required by Gmail and Yahoo for newsletters. Start with v=DMARC1, p=none.",
    )
    add(
        "Encrypted address",
        settings.web.public_url.startswith("https://"),
        "web.public_url needs https:// before real mails can be sent.",
    )
    add("Mail provider", settings.mail.transport == "smtp", "mail.transport has to be smtp to really send mails.")
    add(
        "Bounce reports",
        settings.mail.provider != "none" and bool(os.environ.get(ENV_PREFIX + "WEBHOOK_SECRET")),
        "Without them, dead addresses are only noticed while sending.",
    )
    add("Privacy policy", bool(settings.web.privacy_url), "web.privacy_url is shown below every signup form.")
    add("Confirmed signups", settings.consent.require_double_opt_in, "Proves that a signup is real.")
    return result
