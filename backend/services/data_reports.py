"""Ermittelt den Link zum jeweils neuesten Data Report eines Datensatzes.

Die Bundesbank-Seite eines Datensatzes listet die Data Reports (PDF) mit dem neuesten zuerst. Die PDF-Adressen
enthalten Versionskennungen und ändern sich mit jeder neuen Fassung; sie stehen deshalb nicht im Katalog.
Aufgelöst wird nur die im Katalog hinterlegte Seiten-URL (nie eine Nutzereingabe) und nur auf `www.bundesbank.de`
über HTTPS. Schlägt die Auflösung fehl, bleibt die Datensatz-Seite als Ziel erhalten.
"""

from __future__ import annotations

import logging
import re
import time
import urllib.request
from collections.abc import Callable
from urllib.parse import urljoin, urlsplit

log = logging.getLogger("matchmaking.reports")

ALLOWED_HOST = "www.bundesbank.de"
FETCH_TIMEOUT_S = 10.0
MAX_BYTES = 5_000_000
TTL_OK_S = 6 * 3600
TTL_FALLBACK_S = 10 * 60

_SECTION = re.compile(r'title="Data reports"', re.IGNORECASE)
_PDF_HREF = re.compile(r'href="([^"]+\.pdf)"', re.IGNORECASE)


def _is_allowed(url: str) -> bool:
    parts = urlsplit(url)
    return parts.scheme == "https" and parts.hostname == ALLOWED_HOST


def latest_report_url(page_html: str, page_url: str) -> str | None:
    """Erster PDF-Link unter „Data reports“ (neueste Fassung); `None`, wenn keiner gefunden oder nicht erlaubt."""
    section = _SECTION.search(page_html)
    if not section:
        return None
    match = _PDF_HREF.search(page_html, section.end())
    if not match:
        return None
    url = urljoin(page_url, match.group(1))
    return url if _is_allowed(url) else None


def fetch_page(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "Data-Matchmaking/2.0"})
    with urllib.request.urlopen(request, timeout=FETCH_TIMEOUT_S) as response:  # noqa: S310 (Host geprüft)
        if not _is_allowed(response.geturl()):
            raise ValueError("Weiterleitung auf nicht erlaubten Host.")
        return response.read(MAX_BYTES).decode("utf-8", errors="replace")


class DataReportResolver:
    def __init__(self, fetch: Callable[[str], str] = fetch_page, clock: Callable[[], float] = time.monotonic):
        self._fetch = fetch
        self._clock = clock
        self._cache: dict[str, tuple[float, str]] = {}

    def resolve(self, page_url: str) -> str:
        """URL des neuesten Data Reports; sonst die Datensatz-Seite selbst."""
        if not _is_allowed(page_url):
            return page_url
        cached = self._cache.get(page_url)
        if cached and cached[0] > self._clock():
            return cached[1]
        report: str | None = None
        try:
            report = latest_report_url(self._fetch(page_url), page_url)
        except Exception as exc:  # keine Details an den Nutzer; Ursache nur im Log
            log.warning("Data Report nicht ermittelbar: %s", type(exc).__name__)
        ttl = TTL_OK_S if report else TTL_FALLBACK_S
        target = report or page_url
        self._cache[page_url] = (self._clock() + ttl, target)
        return target
