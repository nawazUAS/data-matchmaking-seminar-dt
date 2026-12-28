"""Strukturierte Ausgabe des LLM (JSON-Schema für OpenAI Structured Outputs).

Bewusst schlank und ohne Constraints/Defaults gehalten, damit das Schema im strengen Modus der API
gültig ist. Die eigentliche Validierung und Begrenzung geschieht serverseitig beim Überführen in
`RequirementProfile` (`research_analyzer.profile_from_llm`).

Das LLM liefert ausschließlich Interpretation der Forschungsfrage. Es hat kein Feld für Datensätze,
Identifikatoren, Mapping-Beziehungen oder Verknüpfungen.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


# Priorität einer Anforderung (Spiegel von `requirements.Priority`); die Felder stehen jeweils am Ende, damit
# `text`/`origin` bzw. die Jahre im Streaming weiterhin zuerst eintreffen (Vorschau, `preview_from_snapshot`).
PriorityValue = Literal["mandatory", "preferred", "optional"]
PriorityBasis = Literal["explicit", "inferred"]
Level = Literal["high", "medium", "low"]


class LLMItem(BaseModel):
    """Angabe ohne Priorität (nur für `research_objective`)."""

    text: str
    origin: Literal["explicit", "inferred"]
    confidence: Level
    rationale: str


class LLMRequirement(LLMItem):
    """Angabe mit Priorität: Einstufung, ob sie explizit gefordert oder abgeleitet ist, Sicherheit, Begründung."""

    priority: PriorityValue
    priority_origin: PriorityBasis
    priority_confidence: Level
    priority_rationale: str


class LLMInformationNeed(LLMRequirement):
    role: Literal["dependent", "explanatory", "control", "context", "unknown"]
    search_terms: list[str]


class LLMTimePeriod(BaseModel):
    start: int | None
    end: int | None
    origin: Literal["explicit", "inferred", "unknown"]
    confidence: Level
    rationale: str
    priority: PriorityValue
    priority_origin: PriorityBasis
    priority_confidence: Level
    priority_rationale: str


class LLMFrequency(BaseModel):
    values: list[Literal["Daily", "Monthly", "Quarterly", "Bi-annual", "Annual"]]
    origin: Literal["explicit", "inferred", "unknown"]
    confidence: Level
    rationale: str
    priority: PriorityValue
    priority_origin: PriorityBasis
    priority_confidence: Level
    priority_rationale: str


class LLMOpenQuestion(BaseModel):
    field: Literal[
        "required_information", "time_period", "observation_units",
        "geographic_scope", "frequency", "analysis_levels",
    ]
    question: str


class LLMAnalysis(BaseModel):
    research_subjects: list[LLMRequirement]
    research_objective: LLMItem | None
    required_information: list[LLMInformationNeed]
    observation_units: list[LLMRequirement]
    analysis_levels: list[LLMRequirement]
    time_period: LLMTimePeriod
    frequency: LLMFrequency
    geographic_scope: list[LLMRequirement]
    linkage_requirements: list[LLMRequirement]
    search_terms: list[str]
    synonyms: list[str]
    open_questions: list[LLMOpenQuestion]
    assumptions: list[str]
