"""Priorisierung der Anforderungen (zwingend / gewünscht / optional): LLM-Ableitung, serverseitige Absicherung,
Rückfragen, Regel-Fallback und API."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.config import Settings
from backend.container import build_services
from backend.main import create_app
from backend.models.llm_schema import LLMAnalysis, LLMFrequency, LLMTimePeriod
from backend.models.requirements import (
    MAX_OPEN_QUESTIONS, Confidence, FrequencyRequirement, InformationNeed, Item, Origin, Periodicity, Priority,
    RequirementProfile, TimePeriod,
)
from backend.services.research_analyzer import ResearchAnalyzer, profile_from_llm, profile_from_rules
from tests.conftest import ROOT
from tests.test_backend_requirements_and_analyzer import FakeBackend, Q, _llm, _need, _period, _req

MAND = dict(priority="mandatory", priority_origin="inferred", priority_confidence="high")
PREF = dict(priority="preferred", priority_origin="inferred", priority_confidence="high")
OPT = dict(priority="optional", priority_origin="inferred", priority_confidence="high")
MAND_EXPL = {**MAND, "priority_origin": "explicit"}


def _need_priorities(p: RequirementProfile) -> dict[str, Priority]:
    return {n.text: n.priority for n in p.required_information}


# --------------------------------------------------------------------------- Einstufung der Informationen
def test_main_variable_is_recognized_as_mandatory():
    llm = _llm(required_information=[_need(
        "Kreditvergabe", "dependent", **MAND, priority_rationale="Hauptvariable der Untersuchung")])
    need = profile_from_llm(Q, llm).required_information[0]
    assert need.priority == Priority.MANDATORY
    assert need.priority_rationale == "Hauptvariable der Untersuchung"
    assert need.priority_confidence in (Confidence.HIGH, Confidence.MEDIUM)


def test_control_variable_with_possible_proxy_is_preferred():
    llm = _llm(required_information=[_need(
        "Bankgröße", "control", origin="inferred", confidence="medium", **PREF,
        priority_rationale="Kontrollvariable; Bilanzsumme oder Mitarbeiterzahl als Proxy vertretbar")])
    need = profile_from_llm(Q, llm).required_information[0]
    assert need.priority == Priority.PREFERRED and "Proxy" in need.priority_rationale


def test_additional_context_information_is_optional():
    llm = _llm(required_information=[_need(
        "Wetterdaten", "context", origin="inferred", confidence="low", **OPT,
        priority_rationale="Zusätzlicher Kontext ohne notwendige Funktion")])
    assert profile_from_llm(Q, llm).required_information[0].priority == Priority.OPTIONAL


def test_priority_applies_to_all_requirement_dimensions():
    llm = _llm(
        research_subjects=[_req("Hochwasserrisiken", **MAND, priority_rationale="Untersuchungsgegenstand")],
        observation_units=[_req("Banken", **PREF)],
        analysis_levels=[_req("Einzelinstitute", origin="inferred", confidence="medium", **OPT)],
        geographic_scope=[_req("Deutschland", **PREF)],
        linkage_requirements=[_req("Bankidentifikator", origin="inferred", confidence="medium", **PREF)],
        frequency=LLMFrequency(values=["Quarterly"], origin="inferred", confidence="medium", rationale="", priority_rationale="", **PREF))
    p = profile_from_llm(Q, llm)
    assert p.research_subjects[0].priority == Priority.MANDATORY
    assert p.observation_units[0].priority == Priority.PREFERRED
    assert p.analysis_levels[0].priority == Priority.OPTIONAL
    assert p.geographic_scope[0].priority == Priority.PREFERRED
    assert p.linkage_requirements[0].priority == Priority.PREFERRED
    assert p.frequency.priority == Priority.PREFERRED and p.frequency.known
    assert p.time_period.priority in set(Priority)


# --------------------------------------------------------------------------- Zeitraum
def test_explicit_period_is_prioritized_as_given():
    llm = _llm(time_period=_period(
        2010, 2020, **MAND_EXPL, priority_rationale="Zeitraum steht in der Frage"))
    tp = profile_from_llm(Q, llm).time_period
    assert tp.priority == Priority.MANDATORY and tp.priority_origin == Origin.EXPLICIT
    assert tp.priority_confidence == Confidence.HIGH


def test_missing_period_is_never_a_knockout_criterion():
    llm = _llm(time_period=LLMTimePeriod(start=None, end=None, origin="unknown", confidence="low", rationale="", priority_rationale="", **MAND))
    p = profile_from_llm("Wie wirkt Geldpolitik auf die Kreditvergabe deutscher Banken?", llm)
    assert not p.time_period.known and p.time_period.priority != Priority.MANDATORY
    with pytest.raises(ValidationError, match="Startjahr"):
        TimePeriod(start=None, end=2010)
    assert TimePeriod(priority=Priority.MANDATORY).priority == Priority.PREFERRED  # ohne Wert nichts zwingend
    assert FrequencyRequirement(priority=Priority.MANDATORY).priority == Priority.PREFERRED


def test_inferred_period_without_reason_is_not_mandatory():
    llm = _llm(time_period=_period(2008, None, origin="inferred", confidence="medium", **MAND))
    tp = profile_from_llm("Wie entwickelte sich die Kreditvergabe nach der Finanzkrise?", llm).time_period
    assert tp.priority == Priority.PREFERRED and tp.priority_confidence == Confidence.LOW
    assert "Begründung" in tp.priority_rationale


def test_same_dimension_gets_different_priority_depending_on_the_question():
    fixed = "Wie wirkte die Reform auf die Kreditvergabe von 2010 bis 2020?"
    open_ = "Wie wirkte die Reform auf die Kreditvergabe nach der Finanzkrise?"
    llm_fixed = _llm(time_period=_period(2010, 2020, **MAND_EXPL,
                                         priority_rationale="Festgelegter Beobachtungszeitraum"))
    llm_open = _llm(time_period=_period(2008, None, origin="inferred", confidence="medium", **PREF,
                                        priority_rationale="Zeitraum nur ungefähr, Alternativen vertretbar"))
    assert profile_from_llm(fixed, llm_fixed).time_period.priority == Priority.MANDATORY
    assert profile_from_llm(open_, llm_open).time_period.priority == Priority.PREFERRED
    # Dieselbe unbegründete Behauptung „ausdrücklich zwingend“ gilt nur dort, wo der Zeitraum in der Frage steht.
    claim = _llm(time_period=_period(2010, 2020, **MAND_EXPL))
    assert profile_from_llm(fixed, claim).time_period.priority == Priority.MANDATORY
    assert profile_from_llm(open_, claim).time_period.priority == Priority.PREFERRED


# --------------------------------------------------------------------------- Unsicherheit und Absicherung
def test_uncertain_mandatory_is_downgraded_and_flagged():
    llm = _llm(required_information=[_need(
        "Zinsniveau", origin="inferred", confidence="medium", priority="mandatory", priority_origin="inferred",
        priority_confidence="low", priority_rationale="Vermutlich wichtig")])
    need = profile_from_llm(Q, llm).required_information[0]
    assert need.priority == Priority.PREFERRED and need.priority_confidence == Confidence.LOW
    assert "unsichere Einstufung" in need.priority_rationale and "Vermutlich wichtig" in need.priority_rationale


def test_mandatory_requires_reason_unless_explicit():
    inferred = _llm(required_information=[_need("Zinsniveau", origin="inferred", confidence="medium", **MAND)])
    assert profile_from_llm(Q, inferred).required_information[0].priority == Priority.PREFERRED
    explicit = _llm(required_information=[_need("Kreditvergabe", **MAND_EXPL)])
    need = profile_from_llm(Q, explicit).required_information[0]
    assert need.priority == Priority.MANDATORY and need.priority_origin == Origin.EXPLICIT


def test_explicit_priority_claim_needs_explicit_value():
    llm = _llm(required_information=[_need("Zinsniveau", origin="inferred", confidence="medium", **MAND_EXPL,
                                           priority_rationale="Kernvariable")])
    need = profile_from_llm(Q, llm).required_information[0]
    # „explicit“ gilt nicht, weil „Zinsniveau“ nicht in der Frage steht; „mandatory“ bleibt nur, weil die abgeleitete
    # Einstufung begründet und mit hoher Sicherheit erfolgte (Verschärfung: „inferred, medium“ würde herabgestuft).
    assert need.priority == Priority.MANDATORY and need.priority_origin == Origin.INFERRED
    assert need.priority_confidence == Confidence.HIGH
    weaker = _llm(required_information=[_need("Zinsniveau", origin="inferred", confidence="medium",
                                              **{**MAND_EXPL, "priority_confidence": "medium"},
                                              priority_rationale="Kernvariable")])
    assert profile_from_llm(Q, weaker).required_information[0].priority == Priority.PREFERRED


# --------------------------------------------------------------------------- Verschärfte Absicherung von „zwingend“
def _prio(llm) -> RequirementProfile:
    return profile_from_llm(Q, llm)


def test_main_variable_stays_mandatory_when_derived_with_high_confidence_and_reason():
    llm = _llm(required_information=[
        _need("Zinsniveau", "explanatory", origin="inferred", confidence="medium", **MAND,
              priority_rationale="Zentrale erklärende Variable der Untersuchung")])
    need = _prio(llm).required_information[0]
    assert need.priority == Priority.MANDATORY and need.priority_origin == Origin.INFERRED
    assert need.priority_confidence == Confidence.HIGH


def test_derived_mandatory_with_medium_confidence_is_downgraded_with_note():
    for role in ("dependent", "explanatory", "unknown"):
        llm = _llm(required_information=[_need(
            "Zinsniveau", role, origin="inferred", confidence="medium", priority="mandatory",
            priority_origin="inferred", priority_confidence="medium", priority_rationale="Vermutlich zentral")])
        need = _prio(llm).required_information[0]
        assert need.priority == Priority.PREFERRED and need.priority_confidence == Confidence.LOW
        assert "Vermutlich zentral" in need.priority_rationale
        assert "ohne hohe Sicherheit" in need.priority_rationale and "Von „zwingend“" in need.priority_rationale


def test_explicit_but_merely_supplementary_requirement_is_not_mandatory():
    # „Kreditvergabe“ steht in der Frage (explizit), ist aber nur Kontrollvariable: Nennung allein genügt nicht.
    llm = _llm(required_information=[_need("Kreditvergabe", "control", **MAND_EXPL)])
    need = _prio(llm).required_information[0]
    assert need.priority == Priority.PREFERRED and need.priority_origin == Origin.EXPLICIT
    assert "Kontroll-/Kontextvariable" in need.priority_rationale
    assert need.priority_confidence == Confidence.MEDIUM  # strukturelle Herabstufung, keine Unsicherheit
    context = _llm(required_information=[_need("Kreditvergabe", "context", **MAND_EXPL)])
    assert _prio(context).required_information[0].priority == Priority.PREFERRED
    # ausdrücklich gefordert UND begründet: bleibt zwingend
    reasoned = _llm(required_information=[_need("Kreditvergabe", "control", **MAND_EXPL,
                                                priority_rationale="Frage verlangt ausdrücklich diese Kontrolle")])
    assert _prio(reasoned).required_information[0].priority == Priority.MANDATORY


def test_linkage_requirements_are_never_mandatory():
    for claim in (MAND, MAND_EXPL):
        llm = _llm(linkage_requirements=[_req("Bankidentifikator", **claim, priority_rationale="Join nötig")])
        link = _prio(llm).linkage_requirements[0]
        assert link.priority == Priority.PREFERRED and "Verknüpfungsvoraussetzung" in link.priority_rationale


def test_rule_fallback_stays_preferred_inferred_low():
    p = profile_from_rules(Q)
    entries = [*p.required_information, *p.research_subjects, p.time_period]
    assert all((e.priority, e.priority_origin, e.priority_confidence) ==
               (Priority.PREFERRED, Origin.INFERRED, Confidence.LOW) for e in entries)


# --------------------------------------------------------------------------- Rückfragen
def test_unclear_priority_leads_to_targeted_question_within_limit():
    llm = _llm(required_information=[_need(
        "Kreditvergabe", origin="inferred", confidence="medium", priority="preferred", priority_origin="inferred",
        priority_confidence="low")])
    p = profile_from_llm(Q, llm)
    questions = {(q.field, q.kind) for q in p.open_questions}
    assert ("required_information", "priority") in questions
    assert len(p.open_questions) <= MAX_OPEN_QUESTIONS
    assert len({q.field for q in p.open_questions}) == len(p.open_questions)  # je Feld höchstens eine


def test_no_priority_question_for_optional_or_confident_entries():
    optional = _llm(required_information=[_need(
        "Wetterdaten", "context", origin="inferred", confidence="low", priority="optional",
        priority_origin="inferred", priority_confidence="low")])
    assert not [q for q in profile_from_llm(Q, optional).open_questions if q.kind == "priority"]
    assert not [q for q in profile_from_llm(Q, _llm()).open_questions if q.kind == "priority"]


def test_missing_information_keeps_missing_question_and_count_limit():
    p = RequirementProfile(research_question=Q, analysis_mode="llm").refresh_open_questions()
    assert len(p.open_questions) == MAX_OPEN_QUESTIONS and {q.kind for q in p.open_questions} == {"missing"}


def test_user_confirmed_priority_removes_the_question():
    llm = _llm(required_information=[_need(
        "Kreditvergabe", origin="inferred", confidence="medium", priority="preferred", priority_origin="inferred",
        priority_confidence="low")])
    p = profile_from_llm(Q, llm)
    need = p.required_information[0]
    need.priority, need.priority_origin, need.priority_confidence = Priority.MANDATORY, Origin.USER, Confidence.HIGH
    assert ("required_information", "priority") not in {(q.field, q.kind) for q in p.refresh_open_questions().open_questions}


def test_user_entered_items_count_as_confirmed():
    assert Item(text="Deutschland", origin=Origin.USER).priority_confidence == Confidence.HIGH
    assert TimePeriod(start=2000).priority_origin == Origin.USER
    assert InformationNeed(text="credit").priority_confidence == Confidence.LOW  # Vorgabe: nicht abgeleitet


# --------------------------------------------------------------------------- Regel-Fallback und Gültigkeit
def test_rule_fallback_is_valid_and_never_mandatory():
    p = profile_from_rules(Q)
    assert p.analysis_mode == "rule_based" and p.required_information
    everything = [*p.research_subjects, *p.required_information, *p.observation_units, *p.geographic_scope, p.time_period]
    assert everything and all(e.priority == Priority.PREFERRED for e in everything)
    assert all(e.priority_confidence == Confidence.LOW and e.priority_rationale for e in everything)
    assert not [q for q in p.open_questions if q.kind == "priority"]
    assert any("Prioritäten" in a for a in p.assumptions)
    assert RequirementProfile.model_validate_json(p.model_dump_json()) == p


def test_llm_profile_roundtrips_and_has_priorities_everywhere():
    p = profile_from_llm(Q, _llm())
    again = RequirementProfile.model_validate(json.loads(p.model_dump_json()))
    assert again == p
    dumped = p.model_dump(mode="json")
    keys = {"priority", "priority_origin", "priority_confidence", "priority_rationale"}
    for entry in (*dumped["research_subjects"], *dumped["required_information"], *dumped["observation_units"],
                  dumped["time_period"], dumped["frequency"]):
        assert keys <= set(entry)


def test_llm_schema_is_strict_compatible_and_has_priority_fields():
    from openai.lib._parsing import type_to_response_format_param

    fmt = type_to_response_format_param(LLMAnalysis)["json_schema"]
    assert fmt["strict"] is True
    defs = fmt["schema"]["$defs"]
    for name in ("LLMRequirement", "LLMInformationNeed", "LLMTimePeriod", "LLMFrequency"):
        assert {"priority", "priority_origin", "priority_confidence", "priority_rationale"} <= set(defs[name]["properties"])
        assert set(defs[name]["required"]) == set(defs[name]["properties"])  # strict: alles Pflicht, keine Defaults
    assert defs["LLMRequirement"]["properties"]["priority"]["enum"] == ["mandatory", "preferred", "optional"]
    assert "priority" not in defs["LLMItem"]["properties"]  # research_objective trägt keine Priorität


def test_analyzer_keeps_priorities_on_llm_and_rule_paths():
    llm = _llm(required_information=[_need("Kreditvergabe", "dependent", **MAND, priority_rationale="Hauptvariable")])
    assert ResearchAnalyzer(FakeBackend(llm)).analyze(Q).required_information[0].priority == Priority.MANDATORY
    fallback = ResearchAnalyzer(FakeBackend(error=RuntimeError("x"))).analyze(Q)
    assert fallback.analysis_mode == "rule_based" and fallback.time_period.priority == Priority.PREFERRED


# --------------------------------------------------------------------------- API
def _client(backend=None) -> TestClient:
    settings = Settings(openai_api_key=None, developer_mode=True, cache_dir=ROOT / ".cache" / "test-priorities")
    return TestClient(create_app(services=build_services(settings, analyzer_backend=backend, use_openai=False)))


def test_api_returns_priorities_and_accepts_user_edits():
    llm = _llm(required_information=[_need("Kreditvergabe", "dependent", **MAND, priority_rationale="Hauptvariable")])
    c = _client(FakeBackend(llm))
    profile = c.post("/api/analyze", json={"question": Q, "method": "llm"}).json()
    need = profile["required_information"][0]
    assert need["priority"] == "mandatory" and need["priority_rationale"] == "Hauptvariable"
    assert {"priority", "priority_origin", "priority_confidence"} <= set(profile["time_period"])
    need.update(priority="optional", priority_origin="user", priority_confidence="high", priority_rationale="")
    refreshed = c.post("/api/profile/refresh", json={"profile": profile}).json()
    assert refreshed["required_information"][0]["priority"] == "optional"
    assert refreshed["required_information"][0]["priority_origin"] == "user"
    assert all("kind" in q for q in refreshed["open_questions"])


def test_api_rejects_invalid_priority_value():
    c = _client()
    profile = c.post("/api/analyze", json={"question": Q, "method": "rules"}).json()
    profile["required_information"][0]["priority"] = "knockout"
    assert c.post("/api/profile/refresh", json={"profile": profile}).status_code == 422


def test_search_uses_priority_without_changing_the_rule_based_default():
    """Die Suche wertet Prioritäten aus (Kern/Erweiterung/Deckelung, siehe tests/test_priority_search.py). Beim
    Regelprofil (alles „gewünscht“) bleibt die Anfrage unverändert; zwingende Bedarfe erscheinen im Ergebnis."""
    c = _client()
    base = c.post("/api/analyze", json={"question": Q, "method": "rules"}).json()
    other = json.loads(json.dumps(base))
    for e in other["required_information"]:
        e["priority"] = "mandatory"
    a = c.post("/api/search", json={"profile": base, "options": {"search_method": "bm25"}}).json()
    b = c.post("/api/search", json={"profile": other, "options": {"search_method": "bm25"}}).json()
    assert set(a["query_terms"]) == set(b["query_terms"])  # Kern statt Erweiterung: dieselben Begriffe
    assert {p for d in a["datasets"] for p in d["covers_priorities"].values()} <= {"preferred"}
    assert {p for d in b["datasets"] for p in d["covers_priorities"].values()} <= {"mandatory"}
