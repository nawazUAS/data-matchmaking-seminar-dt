"""Standardisierter Expertenfragebogen (Version 1): Definition für das Frontend und Validierung der Antworten.

Die Definition ist die einzige Quelle für Fragen, Antwortskalen und Dimensionen; das Frontend rendert sie nur.
Es wird bewusst kein Gesamtscore und keine Gewichtung berechnet.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints

QUESTIONNAIRE_VERSION = 1

Fit = Literal["met", "partly", "not_met", "not_assessable"]

_FIT_OPTIONS = [
    {"value": "met", "label": "Gut erfüllt."},
    {"value": "partly", "label": "Teilweise erfüllt."},
    {"value": "not_met", "label": "Nicht erfüllt."},
    {"value": "not_assessable", "label": "Nicht beurteilbar."},
]

QUESTIONNAIRE: dict[str, Any] = {
    "version": QUESTIONNAIRE_VERSION,
    "questions": [
        {"id": "q1_requirements", "type": "single", "required": True,
         "title": "Qualität der abgeleiteten Datenanforderungen",
         "text": "Inwieweit entsprechen die dargestellten Datenanforderungen Ihrer Einschätzung nach den Anforderungen, "
                 "die sich aus der Forschungsfrage ergeben?",
         "options": [
             {"value": "complete", "label": "Vollständig und sachgerecht."},
             {"value": "mostly", "label": "Überwiegend, aber teilweise unvollständig."},
             {"value": "missing", "label": "Wesentliche Anforderungen fehlen oder sind falsch."},
             {"value": "not_assessable", "label": "Nicht beurteilbar."}]},
        {"id": "q2_overall", "type": "single", "required": True, "primary": True,
         "title": "Eignung der gesamten Datensatzkombination",
         "text": "Wie beurteilen Sie die vom Workflow vorgeschlagene Datengrundlage insgesamt im Hinblick auf die "
                 "Forschungsfrage?",
         "options": [
             {"value": "suitable", "label": "Geeignet",
              "hint": "Die Kombination bildet eine sinnvolle Datengrundlage."},
             {"value": "suitable_with_limits", "label": "Mit Einschränkungen geeignet",
              "hint": "Es bestehen erkennbare Grenzen oder weiterer Prüfbedarf."},
             {"value": "not_suitable", "label": "Nicht geeignet",
              "hint": "Die Kombination kann die Forschungsfrage nicht angemessen unterstützen."},
             {"value": "not_assessable", "label": "Nicht beurteilbar",
              "hint": "Die verfügbaren Informationen reichen nicht aus."}]},
        {"id": "q3_dimensions", "type": "matrix", "required": True,
         "title": "Fachliche Eignungsdimensionen",
         "text": "Wie beurteilen Sie die einzelnen Eigenschaften der vorgeschlagenen Kombination?",
         "rows": [
             {"id": "q3_content", "label": "Inhaltliche Abdeckung"},
             {"id": "q3_unit", "label": "Untersuchungseinheit und Population"},
             {"id": "q3_time", "label": "Zeitliche Abdeckung und Granularität"},
             {"id": "q3_space", "label": "Räumliche Abdeckung"}],
         "options": _FIT_OPTIONS},
        {"id": "q4_linkage", "type": "single", "required": True,
         "title": "Gemeinsame Verwendung und Verknüpfbarkeit",
         "text": "Wie beurteilen Sie die dargestellte Möglichkeit, die empfohlenen Datensätze gemeinsam für die "
                 "Forschungsfrage zu nutzen?",
         "options": [
             {"value": "direct", "label": "Direkt über gemeinsame Identifikatoren plausibel."},
             {"value": "indirect", "label": "Indirekt bzw. mit zusätzlichen Mapping- oder Transformationsschritten plausibel."},
             {"value": "complementary", "label": "Komplementäre Nutzung ohne unmittelbare Datensatzverknüpfung sinnvoll."},
             {"value": "none", "label": "Keine plausible gemeinsame Verwendung erkennbar."},
             {"value": "not_assessable", "label": "Nicht beurteilbar."}]},
        {"id": "q5_composition", "type": "single", "required": True,
         "title": "Umfang und Zusammensetzung",
         "text": "Wie beurteilen Sie die Zusammenstellung der empfohlenen Datensätze?",
         "options": [
             {"value": "all_relevant", "label": "Alle Datensätze leisten einen nachvollziehbaren und relevanten Beitrag."},
             {"value": "some_redundant", "label": "Einzelne Datensätze scheinen redundant oder nur eingeschränkt relevant."},
             {"value": "incomplete", "label": "Die Kombination erscheint unvollständig; weitere Datenquellen wären erforderlich."},
             {"value": "not_assessable", "label": "Nicht beurteilbar."}]},
        {"id": "q6_confidence", "type": "single", "required": True,
         "title": "Sicherheit der eigenen Bewertung",
         "text": "Wie sicher können Sie Ihre Beurteilung auf Grundlage der bereitgestellten Informationen treffen?",
         "options": [
             {"value": "high", "label": "Hoch."},
             {"value": "medium", "label": "Mittel."},
             {"value": "low", "label": "Gering."}]},
        {"id": "q7_comment", "type": "text", "required": False, "max_length": 4000,
         "title": "Fachliche Begründung (optional)",
         "text": "Welche Einschränkungen, fehlenden Informationen oder Verbesserungsmöglichkeiten sehen Sie?"},
    ],
}

# Klartext der Antworten (für Übersicht und Export-Lesbarkeit).
OPTION_LABELS: dict[str, dict[str, str]] = {
    q["id"]: {o["value"]: o["label"] for o in q["options"]}
    for q in QUESTIONNAIRE["questions"] if "options" in q
}


class RatingSubmission(BaseModel):
    """Eine vollständige Bewertung eines Falls. Pflichtfragen ohne Antwort werden mit 422 abgewiesen."""

    model_config = ConfigDict(extra="forbid")

    case_index: int  # 1-basiert; schützt vor versehentlicher Zuordnung zum falschen Fall
    q1_requirements: Literal["complete", "mostly", "missing", "not_assessable"]
    q2_overall: Literal["suitable", "suitable_with_limits", "not_suitable", "not_assessable"]
    q3_content: Fit
    q3_unit: Fit
    q3_time: Fit
    q3_space: Fit
    q4_linkage: Literal["direct", "indirect", "complementary", "none", "not_assessable"]
    q5_composition: Literal["all_relevant", "some_redundant", "incomplete", "not_assessable"]
    q6_confidence: Literal["high", "medium", "low"]
    q7_comment: Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)] | None = None

    def answers(self) -> dict[str, str | None]:
        data = self.model_dump()
        data.pop("case_index")
        data["q7_comment"] = data["q7_comment"] or None
        return data
