"""Contacts with their consent, and lists."""

from __future__ import annotations

from typing import Any

from email_marketing import contacts, countries
from email_marketing.database import execute, insert, now, row, rows, to_utc
from email_marketing.importers.klaviyo.base import SOURCE, Job, moment

REASONS = {
    "HARD_BOUNCE": "hard_bounce",
    "INVALID_EMAIL": "invalid",
    "SPAM_COMPLAINT": "complaint",
    "UNSUBSCRIBE": "unsubscribed",
    "USER_SUPPRESSED": "manual",
}
MAX_PROPERTIES, MAX_LENGTH = 200, 2000


def import_people(job: Job) -> None:
    report, seen, subscribed = job.report, set(), 0
    parameters = {"additional-fields[profile]": "subscriptions", "page[size]": 100}
    for page in job.client.pages("/api/profiles", parameters):
        for profile in page["data"]:
            seen.add(profile["id"])
            report.count("people", "profiles in the old tool")
            details = profile["attributes"]
            marketing = _marketing(details)
            try:
                contacts.normalize(details.get("email") or "")
            except ValueError:
                report.count("people", "left out: no usable mail address")
                continue
            if marketing.get("consent") == "SUBSCRIBED" and _receives(marketing):
                subscribed += 1
            if contacts.is_erased(job.connection, details["email"]):
                report.count("people", "left out: deleted here on request")
                continue
            save_profile(job, profile["id"], details, marketing)
            report.count("people", "saved")
        job.commit()
    _compare(job, seen, subscribed)


def _marketing(details: dict[str, Any]) -> dict[str, Any]:
    return ((details.get("subscriptions") or {}).get("email") or {}).get("marketing") or {}


def _receives(marketing: dict[str, Any]) -> bool:
    return bool(marketing.get("can_receive_email_marketing", True)) and not marketing.get("suppression")


def save_profile(job: Job, external_id: str, details: dict[str, Any], marketing: dict[str, Any]) -> None:
    connection, email = job.connection, details["email"]
    location = details.get("location") or {}
    locale = str(details.get("locale") or "")
    country = countries.code(location.get("country"))
    if country is None and len(locale) == 5 and locale[2] in "-_":
        country = countries.code(locale[3:])
    contact = contacts.save(
        connection,
        email,
        properties=_properties(details, location),
        first_name=str(details.get("first_name") or "").strip()[:255],
        last_name=str(details.get("last_name") or "").strip()[:255],
        language=locale[:2].lower() if locale[:2].isalpha() else None,
        country=country,
    )
    contacts.link(connection, SOURCE, external_id, contact)
    created = moment(details.get("created"))
    if created:
        execute(
            connection, "UPDATE contacts SET created_at = LEAST(created_at, %s) WHERE id = %s", to_utc(created), contact
        )
    _consent(job, contact, email, marketing)


def _properties(details: dict[str, Any], location: dict[str, Any]) -> dict[str, Any]:
    """Only what mails and segments can use. Street, phone number, position and IP address stay behind."""
    found = {name: location.get(name) for name in ("city", "region", "zip", "timezone")}
    found |= {name: details.get(name) for name in ("organization", "title", "external_id")}
    for name, value in (details.get("properties") or {}).items():
        # Names with $ are notes that Klaviyo keeps for itself
        if not name.startswith("$") and 0 < len(name) <= 200:
            found[name] = value
    result = {}
    for name, value in found.items():
        if value is None or value == "" or len(str(value)) > MAX_LENGTH:
            continue
        result[name] = value
        if len(result) == MAX_PROPERTIES:
            break
    return result


def _consent(job: Job, contact: int, email: str, marketing: dict[str, Any]) -> None:
    connection, report = job.connection, job.report
    state = marketing.get("consent")
    if state == "SUBSCRIBED":
        method = " ".join(
            str(marketing[name]) for name in ("method", "method_detail", "custom_method_detail") if marketing.get(name)
        )
        changed = contacts.record_consent(
            connection,
            contact,
            contacts.SUBSCRIBED,
            SOURCE,
            moment(marketing.get("consent_timestamp")),
            bool(marketing.get("double_optin")),
            f"Import: {method}"[:1000] if method else None,
        )
        if not marketing.get("double_optin"):
            report.count("people", "subscribed without a confirmation by mail (single opt-in)")
        if changed and _receives(marketing):
            # Signed up again after an earlier import had blocked the address
            contacts.allow_again(connection, email)
    reasons = {str(entry.get("reason")): moment(entry.get("timestamp")) for entry in marketing.get("suppression") or []}
    if state == "UNSUBSCRIBED" and "UNSUBSCRIBE" not in reasons:
        reasons["UNSUBSCRIBE"] = moment(marketing.get("consent_timestamp") or marketing.get("last_updated"))
    if not reasons and not marketing.get("can_receive_email_marketing", True):
        # Blocked without a reason. Better one mail too few than one too many.
        reasons["USER_SUPPRESSED"] = None
    for reason, happened_at in reasons.items():
        ours = REASONS.get(reason, "manual")
        if ours in ("unsubscribed", "complaint"):
            contacts.record_consent(connection, contact, contacts.UNSUBSCRIBED, SOURCE, happened_at)
        contacts.suppress(connection, email, ours)
        report.count("people", f"blocked: {reason.lower().replace('_', ' ')}")


def _compare(job: Job, seen: set[str], subscribed: int) -> None:
    """The same question to both sides: how many people may be mailed?"""
    double = job.settings.consent.require_double_opt_in
    here = (
        "SELECT COUNT(DISTINCT c.id) FROM contacts c JOIN contact_sources l ON l.contact_id = c.id"
        " AND l.source = 'klaviyo' WHERE "
    )
    report = job.report
    report.count("people", "may be mailed according to the old tool", subscribed)
    without = job.value(here + contacts.mailable_condition(False))
    report.count("people", "of them may be mailed here", job.value(here + contacts.mailable_condition(double)))
    if without != subscribed:
        report.remark(
            "people",
            f"The old tool allows {subscribed} contacts, here {without} are subscribed and not blocked. Reasons can be"
            " a later withdrawal in the shop or here, or two profiles with the same address.",
        )
    if double and (single := without - job.value(here + contacts.mailable_condition(True))):
        report.remark(
            "people",
            f"{single} contacts never confirmed their address by mail. They get no marketing mail while"
            " consent.require_double_opt_in is on.",
        )
    gone = len(set(job.contacts()) - seen)
    if gone:
        report.remark(
            "people", f"{gone} contacts from an earlier import do not exist in the old tool any more. They stay."
        )


def import_lists(job: Job) -> None:
    connection, known, people = job.connection, job.known("lists"), job.contacts()
    last = row(connection, "SELECT synced_until FROM sync_state WHERE source = %s AND kind = 'lists'", SOURCE)
    before, started = last and last["synced_until"], now()
    for entry in list(job.client.all("/api/lists", {"page[size]": 10})):
        name = str(entry["attributes"].get("name") or entry["id"])
        if entry["id"] not in known:
            known[entry["id"]] = insert(connection, "lists", name=name[:191], source=SOURCE, external_id=entry["id"])
        job.report.count("lists", "lists")
        there = here = 0
        path = f"/api/lists/{entry['id']}/profiles"
        fields = {"page[size]": 100, "fields[profile]": "joined_group_at"}
        members = set()
        for page in job.client.pages(path, fields):
            for profile in page["data"]:
                there += 1
                contact = people.get(profile["id"])
                if contact is None:
                    continue
                here += 1
                members.add(contact)
                contacts.join(
                    connection, known[entry["id"]], contact, moment(profile["attributes"].get("joined_group_at"))
                )
            job.commit()
        job.report.count("lists", "memberships", here)
        if there != here:
            job.report.remark(
                "lists",
                f"{name}: {there} members in the old tool, {here} here. The others have no usable mail address.",
            )
        _left(job, known[entry["id"]], members, before)
        job.commit()
    execute(
        connection,
        "INSERT INTO sync_state (source, kind, synced_until) VALUES (%s, 'lists', %s)"
        " ON DUPLICATE KEY UPDATE synced_until = VALUES(synced_until)",
        SOURCE,
        started,
    )
    job.commit()


def _left(job: Job, number: int, members: set[int], before: Any) -> None:
    """Whoever left the list in Klaviyo since the last import leaves it here as well.

    Contacts who joined here in the meantime, for example through a new form, stay.
    """
    if before is None:
        return
    found = rows(
        job.connection,
        "SELECT m.contact_id FROM list_members m JOIN contact_sources s ON s.contact_id = m.contact_id"
        " AND s.source = %s WHERE m.list_id = %s AND m.joined_at < %s",
        SOURCE,
        number,
        before,
    )
    gone = {entry["contact_id"] for entry in found} - members
    for contact in gone:
        contacts.leave(job.connection, number, contact)
    if gone:
        job.report.count("lists", "memberships ended since the last import", len(gone))
