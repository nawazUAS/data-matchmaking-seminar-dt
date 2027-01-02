"""Konfiguration aus Umgebungsvariablen (optional aus einer lokalen `.env`).

Der OpenAI-API-Key wird ausschließlich hier serverseitig gelesen. Er wird nie an das Frontend
ausgeliefert, nie geloggt und steht nie in der Repository-Konfiguration (`.env` ist in `.gitignore`).
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

ROOT = Path(__file__).resolve().parent.parent
MIN_ADMIN_TOKEN_LENGTH = 16

log = logging.getLogger("matchmaking.config")


class ConfigurationError(ValueError):
    """Ungültige Backend-Konfiguration; die Meldung ist deutsch, eindeutig und enthält keine Geheimnisse."""


def _load_dotenv(path: Path) -> None:
    """Minimaler `.env`-Leser (KEY=VALUE). Bereits gesetzte Umgebungsvariablen haben Vorrang."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if value[:1] not in ('"', "'"):  # unquotiert: Inline-Kommentar (` # …`) gehört nicht zum Wert
            value = value.split(" #", 1)[0].strip()
        key, value = key.strip(), value.strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _env_flag(name: str) -> bool:
    """Wahrheitswert aus der Umgebung: nur `true`/`1`/`yes`/`on` (ohne Groß-/Kleinschreibung) aktivieren."""
    return os.environ.get(name, "").strip().lower() in {"true", "1", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    openai_api_key: str | None = field(default=None, repr=False)  # nie in repr/Logs
    # Entwicklersicht: Ableitungs- und Suchverfahren manuell wählbar. Aus (Standard) = Nutzersicht, in der das
    # Backend immer LLM-Analyse bzw. hybride Suche wählt und bei Ausfall automatisch auf Regeln/BM25 zurückfällt.
    developer_mode: bool = False
    # Expertentestmodi (nur per Backend-Konfiguration, nie gleichzeitig): DEV führt den echten Workflow aus und
    # zeichnet ihn auf; FINAL spielt eine veröffentlichte, freigegebene DEV-Aufzeichnung ohne LLM-/Suchausführung ab.
    expert_test_mode_dev: bool = False
    expert_test_mode_final: bool = False
    expert_test_db_path: Path = ROOT / "var" / "expert_test.sqlite3"
    expert_test_cases_path: Path = ROOT / "data" / "expert_test_cases.json"
    # Veröffentlichte FINAL-Versionen werden zusätzlich als Datei abgelegt und beim Start von FINAL eingelesen.
    expert_final_dir: Path = ROOT / "data" / "expert_final"
    # Simulation: größte Pause zwischen zwei wiedergegebenen Stream-Ereignissen und feste Pause für Schritte ohne
    # Stream (Suche/Kombination). 0 schaltet die Pausen ab (Tests).
    expert_replay_max_gap_ms: int = 600
    expert_replay_step_delay_s: float = 1.2
    # Schützt den Administrationsbereich und den Export; ohne (ausreichend langen) Token sind beide gesperrt.
    expert_admin_token: str | None = field(default=None, repr=False)
    # Sicherung der SQLite-Datei in Vercel Blob nach jeder Bewertung (Zugangsdaten kommen aus der Vercel-Umgebung,
    # `BLOB_READ_WRITE_TOKEN` bzw. OIDC; nie aus dem Code). `access` muss zum Zugriffsmodus des Stores passen.
    expert_blob_enabled: bool = False
    expert_blob_access: str = "private"
    expert_blob_pathname: str = "expert-test/expert_test.sqlite3"
    openai_model: str = "gpt-4.1-mini"
    embedding_model: str = "text-embedding-3-small"
    openai_timeout_s: float = 30.0
    datasets_path: Path = ROOT / "data" / "datasets.json"
    mapping_path: Path = ROOT / "data" / "mapping.json"
    frontend_dir: Path = ROOT / "frontend"
    images_dir: Path = (
        ROOT / "images"
    )  # Logos (Hochschule, Bundesbank), unverändert ausgeliefert
    cache_dir: Path = ROOT / ".cache"

    def __post_init__(self) -> None:
        if self.expert_test_mode_dev and self.expert_test_mode_final:
            raise ConfigurationError(
                "Konfigurationsfehler: EXPERT_TEST_MODE_DEV und EXPERT_TEST_MODE_FINAL sind gleichzeitig aktiv. "
                "Bitte höchstens einen der beiden Expertentestmodi aktivieren (beide aus = normaler Betrieb).")
        if self.expert_test_mode_dev and len(self.expert_admin_token or "") < MIN_ADMIN_TOKEN_LENGTH:
            raise ConfigurationError(
                "Konfigurationsfehler: EXPERT_TEST_MODE_DEV benötigt EXPERT_TEST_ADMIN_TOKEN "
                f"mit mindestens {MIN_ADMIN_TOKEN_LENGTH} Zeichen (alle DEV-Funktionen sind nur für Administratoren).")

    @property
    def expert_mode(self) -> Literal["dev", "final"] | None:
        return "dev" if self.expert_test_mode_dev else "final" if self.expert_test_mode_final else None

    @property
    def llm_configured(self) -> bool:
        return bool(self.openai_api_key)


def load_settings() -> Settings:
    _load_dotenv(ROOT / ".env")
    key = (os.environ.get("OPENAI_API_KEY") or "").strip() or None
    admin_token = (os.environ.get("EXPERT_TEST_ADMIN_TOKEN") or "").strip() or None
    db_path = (os.environ.get("EXPERT_TEST_DB_PATH") or "").strip()
    if not db_path and os.environ.get("VERCEL"):  # auf Vercel ist nur /tmp beschreibbar
        db_path = "/tmp/expert_test.sqlite3"
    access = (os.environ.get("EXPERT_TEST_BLOB_ACCESS") or "").strip().lower()
    if _env_flag("EXPERT_TEST_MODE"):  # frühere Einzelvariable: bewusst ohne Wirkung, damit nichts still umgedeutet wird
        log.warning("EXPERT_TEST_MODE wird nicht mehr ausgewertet; bitte EXPERT_TEST_MODE_DEV oder "
                    "EXPERT_TEST_MODE_FINAL verwenden.")
    final_dir = (os.environ.get("EXPERT_TEST_FINAL_DIR") or "").strip()
    return Settings(
        openai_api_key=key,
        developer_mode=_env_flag("DEVELOPER_MODE"),
        expert_test_mode_dev=_env_flag("EXPERT_TEST_MODE_DEV"),
        expert_test_mode_final=_env_flag("EXPERT_TEST_MODE_FINAL"),
        expert_test_db_path=Path(db_path) if db_path else Settings.expert_test_db_path,
        expert_final_dir=Path(final_dir) if final_dir else Settings.expert_final_dir,
        expert_admin_token=admin_token,
        expert_blob_enabled=_env_flag("EXPERT_TEST_BLOB"),
        expert_blob_access=access if access in {"private", "public"} else Settings.expert_blob_access,
        openai_model=os.environ.get("OPENAI_MODEL", "").strip()
        or Settings.openai_model,
        embedding_model=os.environ.get("OPENAI_EMBEDDING_MODEL", "").strip()
        or Settings.embedding_model,
    )
