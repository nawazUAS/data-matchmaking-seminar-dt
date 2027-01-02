"""FINAL-Versionen: Zusammenstellung freigegebener Aufzeichnungen als unveränderliche, versionierte Dateien.

Die Datenbank ist die operative Grundlage (Trigger verhindern jede Änderung). Zusätzlich liegt jede Version als Datei
`final_vNNN.json` vor (Download, Nachvollziehbarkeit, Übernahme in eine andere Umgebung). Beim Start werden Dateien
importiert, die die Datenbank noch nicht kennt; eine abweichende Prüfsumme ist ein Konfigurationsfehler.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

from .cases import ExpertTestError
from .store import ExpertStore
from .workflow import RECORDING_SCHEMA_VERSION, content_hash

log = logging.getLogger("matchmaking.expert")
_FILE = re.compile(r"^final_v(\d{3,})\.json$")


def version_hash(cases: list[dict[str, Any]]) -> str:
    """Prüfsumme über Reihenfolge, Fälle und den Inhalt der ausgewählten Aufzeichnungen."""
    return content_hash([[i, c["case_id"], c["content_hash"]] for i, c in enumerate(cases, start=1)])


def version_document(version: int, label: str, created_at: str, cases: list[dict[str, Any]]) -> dict[str, Any]:
    return {"schema_version": RECORDING_SCHEMA_VERSION, "version": version, "label": label, "created_at": created_at,
            "content_hash": version_hash(cases),
            "cases": [{"position": i, "case_id": c["case_id"], "run_id": c["run_id"],
                       "content_hash": c["content_hash"], "recording": c["recording"]}
                      for i, c in enumerate(cases, start=1)]}


def file_name(version: int) -> str:
    return f"final_v{version:03d}.json"


def write_version_file(directory: Path, document: dict[str, Any]) -> bool:
    """Schreibt die Versionsdatei (nie überschreiben). Fehler (z. B. schreibgeschütztes Dateisystem) nur loggen."""
    path = Path(directory) / file_name(document["version"])
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8") as fh:
            json.dump(document, fh, ensure_ascii=False, indent=2)
    except OSError:
        log.warning("FINAL-Versionsdatei %s konnte nicht geschrieben werden.", path.name, exc_info=True)
        return False
    return True


def import_version_files(store: ExpertStore, directory: Path) -> int:
    """Übernimmt Versionsdateien, die die Datenbank noch nicht kennt; prüft bekannte Versionen auf Abweichung."""
    directory = Path(directory)
    if not directory.is_dir():
        return 0
    imported = 0
    known = {v["version"]: v for v in store.final_versions()}
    for path in sorted(directory.iterdir()):
        match = _FILE.match(path.name)
        if match is None:
            continue
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            cases = [{"case_id": c["case_id"], "run_id": c["run_id"], "content_hash": c["content_hash"],
                      "recording": c["recording"]} for c in sorted(doc["cases"], key=lambda c: c["position"])]
            version = int(doc["version"])
            label, created_at, stated = str(doc["label"]), str(doc["created_at"]), str(doc["content_hash"])
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ExpertTestError(f"FINAL-Versionsdatei nicht lesbar: {path.name}") from exc
        if version != int(match.group(1)) or stated != version_hash(cases):
            raise ExpertTestError(f"FINAL-Versionsdatei ist inkonsistent: {path.name}")
        if version in known:
            if known[version]["content_hash"] != stated:
                raise ExpertTestError(f"FINAL-Version {version} weicht von der gespeicherten Version ab.")
            continue
        store.insert_final_version(version=version, label=label, content_hash=stated, cases=cases, now=created_at)
        imported += 1
    return imported
