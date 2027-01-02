"""Sicherung der Expertentest-Datenbank in Vercel Blob.

Nach jeder abgeschickten Bewertung (und nach einem Zurücksetzen) wird ein konsistentes Abbild der SQLite-Datei
unter festem Pfad überschrieben. Fehlt die lokale Datei beim Start (z. B. flüchtiges Dateisystem auf Vercel), wird
das letzte Abbild zurückgespielt. Die Zugangsdaten kommen ausschließlich aus der Vercel-Umgebung (OIDC bzw.
`BLOB_READ_WRITE_TOKEN`); Fehler werden nur geloggt und brechen nie den Testablauf ab.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

log = logging.getLogger("matchmaking.expert")

SQLITE_MAGIC = b"SQLite format 3\x00"


class BlobBackup:
    def __init__(self, *, access: str, pathname: str, client: Any | None = None) -> None:
        self.access = access
        self.pathname = pathname
        self._client = client  # Modul mit `put_blob`/`get_blob`; in Tests austauschbar

    def _blob(self) -> Any:
        if self._client is None:
            from vercel.blob import sync as blob  # erst bei Bedarf: ohne Blob-Sicherung wird das SDK nie geladen
            self._client = blob
        return self._client

    def upload(self, data: bytes) -> bool:
        try:
            self._blob().put_blob(self.pathname, data, access=self.access, allow_overwrite=True,
                                  content_type="application/vnd.sqlite3", cache_control_max_age=60)
            return True
        except Exception:  # noqa: BLE001 – Sicherung ist nachgelagert; Ursache nur im Log
            log.error("Sicherung der Expertentest-Datenbank in Vercel Blob fehlgeschlagen", exc_info=True)
            return False

    def create_if_absent(self, data: bytes) -> bool:
        """Legt die Sicherung an, wenn im Blob noch nichts liegt. Nur bei eindeutigem „nicht gefunden“: bei jedem
        anderen Fehler (Netz, Zugang) wird nie geschrieben, damit eine vorhandene Sicherung nicht überschrieben wird."""
        try:
            self._blob().head_blob(self.pathname)
            return False
        except FileNotFoundError:  # `BlobNotFoundError` des SDK ist eine `FileNotFoundError`
            return self.upload(data)
        except Exception:  # noqa: BLE001 – Ursache nur im Log
            log.warning("Vorhandensein der Sicherung in Vercel Blob nicht prüfbar", exc_info=True)
            return False

    def download(self) -> bytes | None:
        try:
            return bytes(self._blob().get_blob(self.pathname, access=self.access).body)
        except Exception:  # noqa: BLE001 – u. a. noch keine Sicherung vorhanden
            log.warning("Keine Sicherung der Expertentest-Datenbank in Vercel Blob abrufbar", exc_info=True)
            return None

    def restore_if_missing(self, path: Path) -> bool:
        """Spielt das letzte Abbild ein, wenn die lokale Datenbank fehlt. Gibt an, ob etwas eingespielt wurde."""
        if path.exists():
            return False
        data = self.download()
        if not data or not data.startswith(SQLITE_MAGIC):  # nie Unbekanntes als Datenbank ablegen
            return False
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".restore")
            tmp.write_bytes(data)
            os.replace(tmp, path)
        except OSError:
            log.error("Sicherung der Expertentest-Datenbank konnte nicht eingespielt werden", exc_info=True)
            return False
        log.info("Expertentest-Datenbank aus Vercel Blob wiederhergestellt")
        return True
