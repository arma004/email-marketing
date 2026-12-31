"""Mails with their pictures, and past campaigns."""

from __future__ import annotations

import html
import re
from typing import Any
from urllib.parse import urlsplit

from email_marketing import mails, pictures
from email_marketing.database import insert, to_utc
from email_marketing.importers.klaviyo.api import KlaviyoError
from email_marketing.importers.klaviyo.base import SOURCE, Job, moment
from email_marketing.importers.klaviyo.templates import translate
from email_marketing.render import RenderError

_PICTURE = re.compile(
    r"""(?:src|background)\s*=\s*["'](https://[^"']+)["']|url\(\s*["']?(https://[^"')\s]+)["']?\s*\)""", re.I
)
_LINK = re.compile(r"""href\s*=\s*["'](https?://[^"']+)["']""", re.I)


class Mails:
    """Creates mails out of templates. Every template and every picture is only read once."""

    def __init__(self, job: Job) -> None:
        self.job = job
        self.templates: dict[str, dict[str, Any] | None] = {}
        self.pictures: dict[str, str | None] = {}

    def library(self) -> None:
        """The templates that a person saved in Klaviyo."""
        for entry in self.job.client.all("/api/templates", {"page[size]": 10}):
            self.templates[entry["id"]] = entry["attributes"]
            name = str(entry["attributes"].get("name") or entry["id"])
            self.create(
                f"template:{entry['id']}", name, name, "", entry["id"], ["The old tool stores no subject here."]
            )
            self.job.commit()

    def template(self, number: str | None) -> dict[str, Any] | None:
        if not number:
            return None
        if number not in self.templates:
            try:
                answer = self.job.client.get(f"/api/templates/{number}")
                self.templates[number] = answer["data"]["attributes"]
            except KlaviyoError as error:
                if "status 404" not in str(error):
                    raise
                self.templates[number] = None
        return self.templates[number]

    def create(
        self,
        external_id: str,
        name: str,
        subject: str,
        preheader: str,
        template_id: str | None,
        notes: list[str] | None = None,
    ) -> int:
        known, notes = self.job.known("mails"), list(notes or [])
        if external_id in known:
            # It may have been edited here since then
            self.job.report.count("mails", "known already, not changed")
            return known[external_id]
        template = self.template(template_id) or {}
        source = template.get("html") or ""
        if not source and template.get("text"):
            source = f"<p>{html.escape(template['text'])}</p>".replace("\n", "<br>\n")
        if not source:
            notes.append("The old tool delivered no content for this mail.")
            source = "<p></p>"
        parts = {"subject": subject, "preheader": preheader, "html": source, "text": template.get("text") or ""}
        translated = {part: translate(text) for part, text in parts.items()}
        content = {part: found.text for part, found in translated.items()}
        content["html"] = self.with_own_pictures(content["html"], notes)
        for found in translated.values():
            notes += [f"No counterpart, left out: {tag}" for tag in found.unknown]
            notes += [f"The pool {pool} needs coupon codes." for pool in found.pools]
            notes += [f"The event has to deliver the value {value}." for value in found.data]
        if not content["subject"].strip():
            content["subject"] = name
            notes.append("The subject was empty.")
        if any("klaviyo" in (urlsplit(link).hostname or "") for link in _LINK.findall(content["html"])):
            notes.append("A link leads to the old tool.")
        data = {self.job.settings.shop.default_language: content}
        try:
            mails.build(self.job.connection, self.job.settings, "html", data, mails.SAMPLE_CONTACT)
        except RenderError as error:
            notes.append(f"This mail cannot be sent yet: {error}")
        notes = list(dict.fromkeys(notes))
        known[external_id] = mails.create(
            self.job.connection,
            name,
            data,
            "html",
            source=SOURCE,
            external_id=external_id,
            notes="\n".join(notes)[:20000] or None,
        )
        self.job.report.count("mails", "mails")
        if notes:
            self.job.report.count("mails", "of them with points to check")
        return known[external_id]

    def with_own_pictures(self, source: str, notes: list[str]) -> str:
        """Copies the pictures, so that the mails still work after the account is closed."""

        def replace(match: re.Match[str]) -> str:
            url = match[1] or match[2]
            own = self.picture(html.unescape(url))
            if own is None:
                host = urlsplit(url).hostname or ""
                kind = "could not be copied" if "klaviyo" in host or "cloudfront" in host else "is on another server"
                notes.append(f"A picture {kind}: {url[:200]}")
                return match[0]
            return match[0].replace(url, own)

        return _PICTURE.sub(replace, source)

    def picture(self, url: str) -> str | None:
        if url not in self.pictures:
            content = self.job.client.picture(url)
            name = None
            if content is not None and self.job.dry_run:
                name = pictures.kind(content) and "dry-run"
            elif content is not None:
                name = pictures.save(content)
            self.pictures[url] = f"{self.job.settings.web.public_url}/media/{name}" if name else None
            self.job.report.count("mails", "pictures copied" if name else "pictures left where they are")
        return self.pictures[url]


def import_campaigns(job: Job, content: Mails) -> None:
    """Sent campaigns become an archive that cannot be sent again. Of the others, only the mail is kept."""
    known = job.known("campaigns")
    messages = {"include": "campaign-variations"}
    for page in job.client.pages("/api/campaigns", {"page[size]": 100, "include": "campaign-audiences"}):
        groups = {entry["id"]: entry["attributes"] for entry in page.get("included") or []}
        for campaign in page["data"]:
            if campaign["id"] in known:
                job.report.count("campaigns", "known already, not changed")
                continue
            _campaign(job, content, campaign, groups, job.client.get(_messages(campaign["id"]), messages))
            job.commit()


def _messages(number: str) -> str:
    return f"/api/campaigns/{number}/campaign-messages"


def _campaign(
    job: Job, content: Mails, campaign: dict[str, Any], groups: dict[str, Any], answer: dict[str, Any]
) -> None:
    name = str((campaign["attributes"].get("definition") or {}).get("name") or campaign["id"])
    versions = []
    for entry in answer.get("included") or []:
        details = ((entry.get("attributes") or {}).get("definition") or {}).get("details") or {}
        if entry["type"] == "campaign-variation" and details.get("channel") == "email":
            versions.append((entry["id"], details))
    if not versions:
        job.report.count("campaigns", "left out: not a mail")
        return
    numbers = []
    for position, (number, details) in enumerate(versions):
        title = name if len(versions) == 1 else f"{name} ({chr(65 + position % 26)})"
        subject, preview = str(details.get("subject") or ""), str(details.get("preview_text") or "")
        numbers.append(content.create(f"variation:{number}", title, subject, preview, details.get("template_id")))
    states = [(entry["attributes"].get("definition") or {}) for entry in answer["data"]]
    sent = [state for state in states if state.get("status") == "sent"]
    if not sent:
        job.report.count("campaigns", "never sent, only the mail was saved")
        return
    started = moment((sent[0].get("send_options") or {}).get("send_time")) or moment(
        campaign["attributes"].get("updated_at")
    )
    audience: dict[str, list[dict[str, Any]]] = {"include": [], "exclude": []}
    relation = (campaign.get("relationships") or {}).get("campaign-audiences") or {}
    for link in relation.get("data") or []:
        chosen = (groups.get(link["id"]) or {}).get("definition") or {}
        for side, theirs in (("include", "included"), ("exclude", "excluded")):
            audience[side] += _groups(job, chosen.get(theirs))
    job.known("campaigns")[campaign["id"]] = insert(
        job.connection,
        "campaigns",
        name=name[:191],
        state="archived",
        audience=audience,
        mail_id=numbers[0],
        mail_b_id=numbers[1] if len(numbers) > 1 else None,
        started_at=to_utc(started),
        finished_at=to_utc(started),
        source=SOURCE,
        external_id=campaign["id"],
    )
    job.report.count("campaigns", "campaigns in the archive")
    if len(numbers) > 2:
        job.report.remark("campaigns", f"{name} had {len(numbers)} versions. The archive shows two, all mails exist.")


def _groups(job: Job, numbers: Any) -> list[dict[str, Any]]:
    result = []
    for number in numbers if isinstance(numbers, list) else []:
        for kind, table in (("list", "lists"), ("segment", "segments")):
            if number in job.known(table):
                result.append({"type": kind, "id": job.known(table)[number]})
    return result
