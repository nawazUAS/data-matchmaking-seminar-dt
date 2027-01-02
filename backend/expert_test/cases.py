"""Die zehn Testfälle des Expertentests (Fall-ID, Reihenfolge, Forschungsfrage).

Die Datei `data/expert_test_cases.json` enthält bewusst nur diese drei Angaben je Fall, keine Datensätze, Paper
oder Referenzen. Die Fall-ID ist rein intern und wird den Experten nie angezeigt.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

EXPECTED_CASE_COUNT = 10


class ExpertTestError(Exception):
    """Fachlicher Fehler des Expertentests (Konfiguration, Zustand, Eingabe); Meldung ist deutsch und sicher."""


class ExpertAccessError(ExpertTestError):
    """Keine (gültige) Testsession: wird als HTTP 403 ausgeliefert."""


class ExpertConflictError(ExpertTestError):
    """Aktion passt nicht zum Zustand der Session (z. B. Bewertung ohne Empfehlung): HTTP 409."""


@dataclass(frozen=True)
class ExpertCase:
    case_id: str  # intern, nie im Frontend
    order: int  # 1-basiert
    question: str


def load_cases(path: Path) -> list[ExpertCase]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        cases = [ExpertCase(str(c["case_id"]), int(c["order"]), str(c["research_question"]).strip())
                 for c in raw["cases"]]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ExpertTestError(f"Testfälle konnten nicht gelesen werden: {path.name}") from exc
    cases.sort(key=lambda c: c.order)
    if len(cases) != EXPECTED_CASE_COUNT or [c.order for c in cases] != list(range(1, EXPECTED_CASE_COUNT + 1)):
        raise ExpertTestError(f"Erwartet werden genau {EXPECTED_CASE_COUNT} Testfälle mit der Reihenfolge 1–{EXPECTED_CASE_COUNT}.")
    if len({c.case_id for c in cases}) != len(cases) or any(len(c.question) < 3 for c in cases):
        raise ExpertTestError("Testfälle müssen eindeutige IDs und nichtleere Forschungsfragen haben.")
    return cases
