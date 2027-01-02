"""Gemeinsame Festlegungen der beiden Expertentestmodi (DEV-Aufzeichnung, FINAL-Simulation).

Hier stehen nur Konstanten und kleine Hilfen, die beide Modi teilen: die festen, für Experten unveränderlichen
Workflow-Parameter, die Schritt-IDs der Aufzeichnung und der Vergleich des Administrator-Tokens.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime, timezone
from typing import Any

from ..config import MIN_ADMIN_TOKEN_LENGTH
from ..models.options import RecommendOptions, SearchFilters

WORKFLOW_VERSION = "2.0.0"
RECORDING_SCHEMA_VERSION = 1
ANALYSIS_METHOD = "llm"    # im Expertentest immer das LLM-Verfahren (Fallback auf Regeln steckt im ResearchAnalyzer)
SEARCH_METHOD = "hybrid"   # und immer die hybride Suche (Fallback auf BM25 steckt in DatasetSearch)
# Im Expertentest sind Anforderungen, Filter und Optionen für alle gleich und nicht veränderbar
# (Filter entsprechen den Vorgaben der Oberfläche: fehlendes Endjahr gilt als laufend).
FIXED_FILTERS = SearchFilters(assume_open_end_ongoing=True)
FIXED_OPTIONS = RecommendOptions(search_method=SEARCH_METHOD)

# Die sechs aufgezeichneten Workflow-Schritte (die fachliche Bewertung ist der siebte Schritt und gehört nur zu FINAL).
STEP_QUESTION = "research_question"
STEP_REQUIREMENTS = "requirements_derivation"
STEP_CONFIRMATION = "requirements_confirmation"
STEP_SEARCH = "dataset_search"
STEP_COMBINATION = "combination"
STEP_RESULT = "result_output"
STEP_IDS = (STEP_QUESTION, STEP_REQUIREMENTS, STEP_CONFIRMATION, STEP_SEARCH, STEP_COMBINATION, STEP_RESULT)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def now_iso_ms() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def canonical_json(value: Any) -> str:
    """Stabile JSON-Darstellung (sortierte Schlüssel) als Grundlage für Prüfsummen."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def content_hash(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def admin_token_ok(expected: str | None, supplied: str | None) -> bool:
    """Zeitkonstanter Vergleich; ohne ausreichend langen konfigurierten Token ist der Zugriff immer gesperrt."""
    if not expected or len(expected) < MIN_ADMIN_TOKEN_LENGTH or not supplied:
        return False
    return hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8"))
