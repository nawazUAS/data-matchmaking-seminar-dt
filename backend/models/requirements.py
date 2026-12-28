"""Anforderungsprofil (Datenbedarf) einer Forschungsfrage.

Jede Angabe trägt ihre Herkunft (`Origin`) und eine Sicherheitsstufe (`Confidence`):
- EXPLICIT: steht ausdrücklich in der Forschungsfrage,
- INFERRED: vom System (LLM oder Regeln) abgeleitet,
- USER:     vom Nutzer eingegeben oder bestätigt,
- UNKNOWN:  noch unbekannt (wird als Rückfrage angeboten).

Zusätzlich trägt jede Angabe eine Priorität (`Priority`: zwingend / gewünscht / optional) mit eigener Herkunft,
Sicherheit und kurzer Begründung (`Prioritized`). Die Priorität beschreibt die fachliche Bedeutung für die
Forschungsfrage; die Datensatzsuche wertet sie aus (Suchbegriffe, K.-o. nur bei zwingendem Zeitraum, Darstellung
der Bedarfsabdeckung).

Das Profil enthält bewusst keine Datensatznamen, Identifikatoren oder Verknüpfungen.
Diese stammen ausschließlich aus dem Katalog (`data/datasets.json`, `data/mapping.json`).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
Term = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]


class Origin(StrEnum):
    EXPLICIT = "explicit"
    INFERRED = "inferred"
    USER = "user"
    UNKNOWN = "unknown"


class Confidence(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class Role(StrEnum):
    DEPENDENT = "dependent"
    EXPLANATORY = "explanatory"
    CONTROL = "control"
    CONTEXT = "context"
    UNKNOWN = "unknown"


ROLE_LABELS: dict[str, str] = {
    Role.DEPENDENT: "Quelle für abhängige Variablen",
    Role.EXPLANATORY: "Quelle für erklärende Variablen",
    Role.CONTROL: "Quelle für Kontrollvariablen",
    Role.CONTEXT: "Ergänzende Kontextdaten",
}


class Priority(StrEnum):
    """Fachliche Bedeutung einer Anforderung für die konkrete Forschungsfrage."""

    MANDATORY = "mandatory"   # unverzichtbar: ohne sie ist ein Datensatz für diese Anforderung ungeeignet
    PREFERRED = "preferred"   # gewünscht: verbessert die Untersuchung, ersetzbar durch vertretbare Alternative
    OPTIONAL = "optional"     # zusätzlicher Nutzen, für die Beantwortung nicht erforderlich


PRIORITY_LABELS: dict[str, str] = {
    Priority.MANDATORY: "Zwingend",
    Priority.PREFERRED: "Gewünscht",
    Priority.OPTIONAL: "Optional",
}


class Periodicity(StrEnum):
    """Periodizitäten des Katalogs, die als gewünschte Frequenz auswählbar sind."""

    DAILY = "Daily"
    MONTHLY = "Monthly"
    QUARTERLY = "Quarterly"
    BI_ANNUAL = "Bi-annual"
    ANNUAL = "Annual"


QuestionField = Literal[
    "required_information", "time_period", "observation_units",
    "geographic_scope", "frequency", "analysis_levels",
]

# Rückfragen nur zu den Angaben, die die Datensuche tatsächlich steuern und die ein Forschender vor
# Kenntnis der Datensätze beantworten kann. Einheit, Ebene und Frequenz werden nicht erfragt.
# Reihenfolge = Priorität der Rückfragen; es werden höchstens MAX_OPEN_QUESTIONS gestellt.
QUESTION_PRIORITY: tuple[str, ...] = ("required_information", "time_period", "geographic_scope")
MAX_OPEN_QUESTIONS = 3
DEFAULT_QUESTIONS: dict[str, str] = {
    "required_information": "Welche Informationen bzw. Variablen sind für deine Untersuchung besonders relevant?",
    "time_period": "Für welchen Zeitraum benötigst du die Daten (von/bis Jahr)?",
    "observation_units": "Auf welcher Beobachtungseinheit sollen die Daten vorliegen "
                         "(z. B. Banken, Unternehmen, Haushalte, Regionen)?",
    "geographic_scope": "Soll sich die Untersuchung auf eine Region beschränken (z. B. Deutschland, Euroraum)?",
    "frequency": "Welche zeitliche Frequenz wird benötigt (täglich, monatlich, quartalsweise, jährlich)?",
    "analysis_levels": "Auf welcher Ebene soll analysiert werden "
                       "(z. B. einzelne Institute, Regionen, aggregiert)?",
}
# Rückfragen zur Priorität: nur zu bekannten Angaben, deren Einstufung unsicher ist (LLM-Analyse).
PRIORITY_QUESTIONS: dict[str, str] = {
    "required_information": "Welche der genannten Informationen sind für deine Untersuchung zwingend, "
                            "welche nur wünschenswert?",
    "time_period": "Ist der genannte Zeitraum für deine Untersuchung zwingend oder flexibel?",
    "geographic_scope": "Ist die genannte Region zwingend oder nur ein Schwerpunkt?",
}


class Prioritized(BaseModel):
    """Priorität einer Anforderung mit Herkunft, Sicherheit und Begründung.

    Ohne abgeleitete Einstufung (Vorgabe) gilt „gewünscht“ mit geringer Sicherheit, nie „zwingend“.
    """

    priority: Priority = Priority.PREFERRED
    priority_origin: Origin = Origin.UNKNOWN
    priority_confidence: Confidence = Confidence.LOW
    priority_rationale: Note = ""

    def _settle_user_priority(self) -> None:
        """Vom Nutzer eingegebene Angaben gelten mit ihrer (Vorgabe-)Priorität als vom Nutzer bestätigt."""
        if getattr(self, "origin", None) == Origin.USER and self.priority_origin == Origin.UNKNOWN:
            self.priority_origin, self.priority_confidence = Origin.USER, Confidence.HIGH


class Item(Prioritized):
    """Eine einzelne Anforderungsangabe mit Herkunft und Sicherheit."""

    text: Text
    origin: Origin = Origin.INFERRED
    confidence: Confidence = Confidence.MEDIUM
    rationale: Note = ""

    @model_validator(mode="after")
    def _check(self) -> Item:
        self._settle_user_priority()
        return self


class InformationNeed(Item):
    """Benötigte Information/Variable. `role` nur, wenn aus der Frage ableitbar."""

    role: Role = Role.UNKNOWN
    search_terms: list[Term] = Field(default_factory=list, max_length=15)


class TimePeriod(Prioritized):
    start: int | None = Field(default=None, ge=1800, le=2100)
    end: int | None = Field(default=None, ge=1800, le=2100)
    origin: Origin = Origin.UNKNOWN
    confidence: Confidence = Confidence.LOW
    rationale: Note = ""

    @model_validator(mode="after")
    def _check(self) -> TimePeriod:
        if self.end is not None and self.start is None:
            raise ValueError("Ein Endjahr setzt ein Startjahr voraus.")
        if self.start is not None and self.end is not None and self.end < self.start:
            raise ValueError("Das Endjahr darf nicht vor dem Startjahr liegen.")
        if self.start is None:
            self.origin, self.confidence = Origin.UNKNOWN, Confidence.LOW
            if self.priority == Priority.MANDATORY:  # ohne Wert gibt es nichts, was zwingend sein könnte
                self.priority = Priority.PREFERRED
        elif self.origin == Origin.UNKNOWN:
            self.origin = Origin.USER
        self._settle_user_priority()
        return self

    @property
    def known(self) -> bool:
        return self.start is not None


class FrequencyRequirement(Prioritized):
    values: list[Periodicity] = Field(default_factory=list, max_length=5)
    origin: Origin = Origin.UNKNOWN
    confidence: Confidence = Confidence.LOW
    rationale: Note = ""

    @model_validator(mode="after")
    def _check(self) -> FrequencyRequirement:
        if not self.values:
            self.origin, self.confidence = Origin.UNKNOWN, Confidence.LOW
            if self.priority == Priority.MANDATORY:
                self.priority = Priority.PREFERRED
        elif self.origin == Origin.UNKNOWN:
            self.origin = Origin.USER
        self._settle_user_priority()
        return self

    @property
    def known(self) -> bool:
        return bool(self.values)


class OpenQuestion(BaseModel):
    """Rückfrage: `missing` = Angabe fehlt, `priority` = Angabe bekannt, aber ihre Priorität unsicher."""

    field: QuestionField
    question: Text
    kind: Literal["missing", "priority"] = "missing"


class RequirementProfile(BaseModel):
    """Strukturiertes Anforderungsprofil (Ausgabe der Forschungsfragenanalyse, vom Nutzer editierbar)."""

    research_question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=2000)]
    research_subjects: list[Item] = Field(default_factory=list, max_length=15)
    research_objective: Item | None = None
    required_information: list[InformationNeed] = Field(default_factory=list, max_length=12)
    observation_units: list[Item] = Field(default_factory=list, max_length=10)
    analysis_levels: list[Item] = Field(default_factory=list, max_length=10)
    time_period: TimePeriod = Field(default_factory=TimePeriod)
    frequency: FrequencyRequirement = Field(default_factory=FrequencyRequirement)
    geographic_scope: list[Item] = Field(default_factory=list, max_length=10)
    linkage_requirements: list[Item] = Field(default_factory=list, max_length=10)
    search_terms: list[Term] = Field(default_factory=list, max_length=40)
    synonyms: list[Term] = Field(default_factory=list, max_length=40)
    open_questions: list[OpenQuestion] = Field(default_factory=list, max_length=10)
    assumptions: list[Text] = Field(default_factory=list, max_length=15)
    analysis_mode: Literal["llm", "rule_based", "manual"] = "manual"
    notices: list[Text] = Field(default_factory=list, max_length=10)

    def is_known(self, field: str) -> bool:
        value = getattr(self, field)
        if field in ("time_period", "frequency"):
            return value.known
        return bool(value)

    def priority_unclear(self, field: str) -> bool:
        """Bekannte Angabe mit unsicherer, nicht optionaler Priorität (nur bei LLM-Analyse; Regeln können sie
        nicht ableiten und fragen deshalb nicht bei jeder Angabe nach)."""
        if self.analysis_mode != "llm" or not self.is_known(field):
            return False
        value = getattr(self, field)
        entries = [value] if field in ("time_period", "frequency") else value
        return any(e.priority != Priority.OPTIONAL and e.priority_confidence == Confidence.LOW for e in entries)

    def refresh_open_questions(self) -> RequirementProfile:
        """Rückfragen zu unbekannten Feldern und zu bekannten Angaben mit unsicherer Priorität
        (höchstens `MAX_OPEN_QUESTIONS`, je Feld eine; nie zu rein optionalen Angaben).

        Formulierungen des LLM bleiben erhalten, solange das Feld unbekannt ist.
        """
        vorhanden = {q.field: q.question for q in self.open_questions if q.kind == "missing"}
        neu: list[OpenQuestion] = []
        for field in QUESTION_PRIORITY:
            if not self.is_known(field):
                neu.append(OpenQuestion(field=field, question=vorhanden.get(field, DEFAULT_QUESTIONS[field])))
            elif self.priority_unclear(field):
                neu.append(OpenQuestion(field=field, question=PRIORITY_QUESTIONS[field], kind="priority"))
            if len(neu) >= MAX_OPEN_QUESTIONS:
                break
        self.open_questions = neu
        return self
