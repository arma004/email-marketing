"""Reads from the API of Klaviyo. It never writes, so a key with read access is enough."""

from __future__ import annotations

import gzip
import json
import logging
import os
import re
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import requests

from email_marketing import pictures
from email_marketing.importers.base import ImportFailed

BASE = "https://a.klaviyo.com"
REVISION = "2026-10-15"
ATTEMPTS = 7
_PICTURE_HOSTS = re.compile(r"([a-z0-9-]+\.)*(klaviyo\.com|klaviyocdn\.com|cloudfront\.net)", re.I)

log = logging.getLogger(__name__)


class KlaviyoError(ImportFailed):
    """Klaviyo refused a request or did not answer."""


class Client:
    """export is a folder that gets a copy of every answer, as a backup of the whole account."""

    def __init__(self, key: str, session: requests.Session | None = None, export: Path | None = None) -> None:
        self._headers = {
            "Authorization": f"Klaviyo-API-Key {key}",
            "revision": REVISION,
            "Accept": "application/vnd.api+json",
        }
        self._session = session or requests.Session()
        self._export = export
        if export:
            export.mkdir(mode=0o700, parents=True, exist_ok=True)

    def get(self, path: str, parameters: dict[str, Any] | None = None) -> dict[str, Any]:
        url = path if path.startswith("https://") else f"{BASE}{path}"
        # The key only ever goes to Klaviyo, also if an answer names another address
        if urlsplit(url).netloc != urlsplit(BASE).netloc:
            raise KlaviyoError("Klaviyo named an unexpected address")
        problem = ""
        for attempt in range(ATTEMPTS):
            wait = min(2.0**attempt, 60)
            try:
                response = self._session.get(
                    url, params=parameters, headers=self._headers, timeout=60, allow_redirects=False
                )
            except (requests.ConnectionError, requests.Timeout) as error:
                problem = type(error).__name__
            else:
                if response.status_code == 200:
                    try:
                        answer = response.json()
                    except ValueError:
                        problem = "an answer that is not JSON"
                    else:
                        self._keep(urlsplit(url).path, response.text)
                        return answer
                elif response.status_code == 429 or response.status_code >= 500:
                    problem = f"status {response.status_code}"
                    wait = max(wait, _seconds(response.headers.get("Retry-After")))
                else:
                    raise KlaviyoError(_explain(response, urlsplit(url).path))
            if attempt < ATTEMPTS - 1:
                log.info("Klaviyo is busy (%s), next try in %.0f s", problem, wait)
                time.sleep(wait)
        raise KlaviyoError(f"Klaviyo did not answer after {ATTEMPTS} tries ({problem})")

    def _keep(self, path: str, text: str) -> None:
        if self._export is None:
            return
        # /api/lists/abc/profiles becomes lists_profiles.jsonl.gz, with one answer per line
        name = "_".join(part for part in path.split("/")[2::2] if re.fullmatch(r"[a-z-]+", part)) or "other"
        file = self._export / f"{name}.jsonl.gz"
        raw = os.fdopen(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "ab")
        with raw, gzip.open(raw, "at", encoding="utf-8") as output:
            output.write(json.dumps({"path": path, "answer": json.loads(text)}, ensure_ascii=False) + "\n")

    def pages(self, path: str, parameters: dict[str, Any] | None = None) -> Iterator[dict[str, Any]]:
        page = self.get(path, parameters)
        while True:
            yield page
            following = (page.get("links") or {}).get("next")
            if not following:
                return
            page = self.get(following)

    def all(self, path: str, parameters: dict[str, Any] | None = None) -> Iterator[dict[str, Any]]:
        for page in self.pages(path, parameters):
            yield from page["data"]

    def picture(self, url: str) -> bytes | None:
        """A picture from the storage of Klaviyo. Other addresses are left alone."""
        parts = urlsplit(url)
        if parts.scheme != "https" or not _PICTURE_HOSTS.fullmatch(parts.hostname or "") or parts.port:
            return None
        try:
            # Without the key: pictures are public
            with self._session.get(url, timeout=30, allow_redirects=False, stream=True) as response:
                if response.status_code != 200:
                    return None
                content = b""
                for part in response.iter_content(65536):
                    content += part
                    if len(content) > pictures.MAX_BYTES:
                        return None
                return content
        except requests.RequestException:
            return None


def _seconds(value: str | None) -> float:
    try:
        return min(max(float(value or 0), 0), 300)
    except ValueError:
        return 0


def _explain(response: requests.Response, path: str) -> str:
    if response.status_code == 401:
        return "Klaviyo does not accept the key"
    if response.status_code == 403:
        return f"The key may not read {path}. It needs read access to everything that is imported"
    try:
        detail = str(response.json()["errors"][0]["detail"])[:200]
    except (ValueError, LookupError, TypeError):
        detail = ""
    return f"Klaviyo refused {path} (status {response.status_code}) {detail}".strip()
