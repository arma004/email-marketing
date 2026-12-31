"""Reports from the delivery provider: dead addresses and spam complaints.

Whoever keeps mailing them loses the reputation of the sender. So both are blocked at once.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import requests
from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from pymysql.connections import Connection

from email_marketing import contacts
from email_marketing.database import execute, now, row
from email_marketing.queue import pause
from email_marketing.settings import credential, is_address

HARD, SOFT, COMPLAINT, UNSUBSCRIBED = "hard", "soft", "complaint", "unsubscribed"
# A provider blocks senders above roughly these rates. Stop earlier than that.
MAX_BOUNCES, MAX_COMPLAINTS, ENOUGH = 0.05, 0.003, 200
_SNS_HOST = re.compile(r"https://sns\.[a-z0-9-]+\.amazonaws\.com/")


class ReportError(Exception):
    """The report is not genuine or cannot be read."""


@dataclass(frozen=True)
class Report:
    kind: str
    email: str
    references: tuple[str, ...] = ()


def read(provider: str, body: bytes, get: Callable[..., Any] = requests.get) -> list[Report]:
    try:
        data = json.loads(body)
        if not isinstance(data, dict):
            raise ReportError("not an object")
        return {"ses": _ses, "brevo": _brevo, "mailgun": _mailgun, "postmark": _postmark}[provider](data, get)
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise ReportError(f"unknown form ({type(error).__name__})") from None


def _brevo(data: dict[str, Any], get: Any) -> list[Report]:
    kinds = {
        "hard_bounce": HARD,
        "invalid_email": HARD,
        "soft_bounce": SOFT,
        "spam": COMPLAINT,
        "unsubscribed": UNSUBSCRIBED,
    }
    kind = kinds.get(data["event"])
    return [Report(kind, data["email"], (str(data.get("message-id") or "").strip("<>"),))] if kind else []


def _postmark(data: dict[str, Any], get: Any) -> list[Report]:
    references = (str(data.get("MessageID") or ""),)
    if data["RecordType"] == "SpamComplaint":
        return [Report(COMPLAINT, data["Email"], references)]
    if data["RecordType"] == "Bounce":
        return [Report(HARD if data["TypeCode"] == 1 else SOFT, data["Email"], references)]
    return []


def _mailgun(data: dict[str, Any], get: Any) -> list[Report]:
    signature = data["signature"]
    expected = hmac.new(
        credential("MAILGUN_SIGNING_KEY").encode(),
        f"{signature['timestamp']}{signature['token']}".encode(),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected, str(signature["signature"])):
        raise ReportError("wrong signature")
    if abs(time.time() - int(signature["timestamp"])) > 24 * 3600:
        raise ReportError("too old")
    event = data["event-data"]
    kind = {"complained": COMPLAINT, "unsubscribed": UNSUBSCRIBED}.get(event["event"])
    if event["event"] == "failed":
        kind = HARD if event["severity"] == "permanent" else SOFT
    if not kind:
        return []
    reference = str(((event.get("message") or {}).get("headers") or {}).get("message-id") or "")
    return [Report(kind, event["recipient"], (reference.strip("<>"),))]


def _ses(data: dict[str, Any], get: Any) -> list[Report]:
    _verify_sns(data, get)
    if data["TopicArn"] != credential("SES_TOPIC_ARN"):
        raise ReportError("wrong topic")
    if data["Type"] == "SubscriptionConfirmation":
        if not _SNS_HOST.match(data["SubscribeURL"]):
            raise ReportError("wrong address")
        get(data["SubscribeURL"], timeout=20, allow_redirects=False)
        return []
    if data["Type"] != "Notification":
        return []
    message = json.loads(data["Message"])
    kind = message.get("notificationType") or message.get("eventType")
    mail = message.get("mail") or {}
    references = (str(mail.get("messageId") or ""),)
    if kind == "Bounce":
        bounce = message["bounce"]
        level = HARD if bounce["bounceType"] == "Permanent" else SOFT
        return [Report(level, entry["emailAddress"], references) for entry in bounce["bouncedRecipients"]]
    if kind == "Complaint":
        people = message["complaint"]["complainedRecipients"]
        return [Report(COMPLAINT, entry["emailAddress"], references) for entry in people]
    return []


def _verify_sns(data: dict[str, Any], get: Any) -> None:
    """Checks the signature of Amazon SNS."""
    if data["Type"] == "Notification":
        names = ["Message", "MessageId", "Subject", "Timestamp", "TopicArn", "Type"]
    else:
        names = ["Message", "MessageId", "SubscribeURL", "Timestamp", "Token", "TopicArn", "Type"]
    text = "".join(f"{name}\n{data[name]}\n" for name in names if data.get(name) is not None)
    url = data["SigningCertURL"]
    if not _SNS_HOST.match(url) or not url.endswith(".pem"):
        raise ReportError("wrong certificate address")
    method = {"1": hashes.SHA1(), "2": hashes.SHA256()}[data["SignatureVersion"]]  # noqa: S303
    answer = get(url, timeout=20, allow_redirects=False)
    if answer.status_code != 200:
        raise ReportError("certificate not available")
    key = x509.load_pem_x509_certificate(answer.content).public_key()
    try:
        key.verify(base64.b64decode(data["Signature"]), text.encode(), padding.PKCS1v15(), method)
    except InvalidSignature:
        raise ReportError("wrong signature") from None


def apply(connection: Connection, reports: list[Report]) -> int:
    """Blocks the addresses and marks the mails. Returns how many reports could be used."""
    used = 0
    for report in reports:
        email = report.email.strip().strip("<>").lower()
        if not is_address(email):
            continue
        used += 1
        message = None
        for reference in filter(None, report.references):
            message = row(
                connection,
                "SELECT m.id, m.contact_id FROM messages m JOIN contacts c ON c.id = m.contact_id"
                " WHERE (m.message_ref = %s OR m.provider_id = %s) AND c.email = %s",
                reference[:191],
                reference[:191],
                email,
            )
            if message:
                break
        contact = row(connection, "SELECT id FROM contacts WHERE email = %s", email)
        if report.kind == SOFT:
            if message:
                execute(connection, "UPDATE messages SET detail = 'soft bounce' WHERE id = %s", message["id"])
            continue
        column = {HARD: "bounced_at", COMPLAINT: "complained_at", UNSUBSCRIBED: "unsubscribed_at"}[report.kind]
        if message:
            execute(
                connection, f"UPDATE messages SET {column} = COALESCE({column}, %s) WHERE id = %s", now(), message["id"]
            )
        reason = {HARD: "hard_bounce", COMPLAINT: "complaint", UNSUBSCRIBED: "unsubscribed"}[report.kind]
        contacts.suppress(connection, email, reason)
        if contact and report.kind != HARD:
            contacts.withdraw(connection, contact["id"], f"provider: {report.kind}")
    _protect(connection)
    return used


def _protect(connection: Connection) -> None:
    """Stops all sending when too many mails bounce or are reported as spam."""
    numbers = row(
        connection,
        "SELECT COUNT(*) AS sent, COUNT(bounced_at) AS bounces, COUNT(complained_at) AS complaints FROM messages"
        " WHERE state = 'sent' AND kind IN ('campaign', 'flow') AND sent_at > UTC_TIMESTAMP() - INTERVAL 1 DAY",
    )
    if numbers["sent"] < ENOUGH:
        return
    if numbers["bounces"] / numbers["sent"] > MAX_BOUNCES:
        pause(connection, "too many bounces")
    elif numbers["complaints"] / numbers["sent"] > MAX_COMPLAINTS:
        pause(connection, "too many spam complaints")
