"""Gezielte Tests für die schrittweise Generierung und Bewertung von Datensatzkombinationen.

Prüft:
1. Zweierkombinationen als Ausgangspunkt (direkt, indirekt 1-Schritt, indirekt Mehrschritt, keine Verknüpfung)
2. Eignung der Zweierkombination (inhaltlicher Beitrag beider Partner, Ausschluss redundanter Partner)
3. Schrittweise Erweiterung auf Dreierkombinationen nur bei ungedecktem Informationsbedarf
4. Ausschluss von Dreierkombinationen bei bereits vollständiger Abdeckung durch das Paar (Parzimonie)
5. Ausschluss von Dreierkombinationen bei redundanten Drittkandidaten oder Zeitkonflikten
6. Erhalt mehrerer plausibler Zweierkombinationen als Alternativen
"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import pytest

from backend.config import Settings
from backend.container import build_services
from backend.models.options import RecommendOptions, SearchFilters
from backend.models.requirements import InformationNeed, RequirementProfile, Role, TimePeriod
from backend.models.results import Status, EmpiricalEvidence
from tests.conftest import raw_dataset


def _build_test_services(datasets: list[dict], edges: list[list[str]] | None = None):
    d_path = Path(tempfile.mkdtemp()) / "datasets.json"
    m_path = Path(tempfile.mkdtemp()) / "mapping.json"
    d_path.write_text(json.dumps(datasets), encoding="utf-8")
    m_path.write_text(json.dumps(edges or []), encoding="utf-8")
    return build_services(
        Settings(openai_api_key=None, datasets_path=d_path, mapping_path=m_path),
        use_openai=False,
    )


def test_stepwise_pair_direct_link_and_contribution():
    """Zweierkombination mit direktem gemeinsamen Identifikator und komplementärem Informationsbeitrag."""
    raw_data = [
        raw_dataset("DS_A", name="Corporate Balance Sheet Statistics", category="Enterprises", identifiers=["ID_1"], periodicity="Annual"),
        raw_dataset("DS_B", name="Corporate Patent Citations Registry", category="Enterprises", identifiers=["ID_1"], periodicity="Monthly"),
    ]
    sv = _build_test_services(raw_data)

    profile = RequirementProfile(
        research_question="corporate balance sheets and patent innovation",
        search_terms=["balance", "patent"],
        required_information=[
            InformationNeed(text="balance sheets", search_terms=["balance", "sheets"]),
            InformationNeed(text="patent innovation", search_terms=["patent", "innovation"]),
        ],
    )
    r = sv.recommender.recommend(profile, SearchFilters(), RecommendOptions(top_datasets=5))
    assert r.primary_recommendation is not None
    assert r.primary_recommendation.recommendation_type == "combination"
    assert {m.abbreviation for m in r.primary_recommendation.members} == {"DS_A", "DS_B"}
    assert r.primary_recommendation.kind == "direct"
    assert r.primary_recommendation.compatibility.mapping_steps == 0


def test_stepwise_pair_indirect_multi_step_documented():
    """Zweierkombination über mehrstufige Mapping-Kette mit korrekter Dokumentation der Schritte."""
    # ID_A -> ID_X -> ID_B (2 Mapping-Schritte)
    edges = [["ID_A", "ID_X"], ["ID_X", "ID_B"]]
    raw_data = [
        raw_dataset("DS_A", name="Foreign Direct Investment Register", category="Enterprises", identifiers=["ID_A"]),
        raw_dataset("DS_B", name="Commercial Bank Loan Portfolio", category="Banks", identifiers=["ID_B"]),
    ]
    sv = _build_test_services(raw_data, edges)

    profile = RequirementProfile(
        research_question="foreign direct investment and commercial bank lending",
        search_terms=["investment", "lending"],
        required_information=[
            InformationNeed(text="direct investment", search_terms=["foreign", "investment"]),
            InformationNeed(text="bank lending", search_terms=["commercial", "lending"]),
        ],
    )
    r = sv.recommender.recommend(profile, SearchFilters(), RecommendOptions(top_datasets=5))
    assert r.primary_recommendation is not None
    assert {m.abbreviation for m in r.primary_recommendation.members} == {"DS_A", "DS_B"}
    assert r.primary_recommendation.kind == "indirect"
    assert r.primary_recommendation.compatibility.mapping_steps == 2
    # Einschränkungshinweis zur Kettenlänge muss dokumentiert sein
    assert any("2 Mapping-Schritte" in lim or "Kettenlänge" in lim for lim in r.primary_recommendation.limitations)


def test_stepwise_pair_unlinked_requires_genuine_complementarity():
    """Unverbundene Zweierkombination wird nur bei nachvollziehbarem komplementärem Mehrwert gebildet."""
    raw_data = [
        raw_dataset("SURVEY_HH", name="Household Financial Expectations", category="Households", identifiers=[]),
        raw_dataset("SURVEY_FIRM", name="Firm Investment Expectations", category="Enterprises", identifiers=[]),
    ]
    sv = _build_test_services(raw_data)

    profile = RequirementProfile(
        research_question="expectations of households and firms",
        search_terms=["expectations", "household", "firm"],
        required_information=[
            InformationNeed(text="household expectations", role=Role.EXPLANATORY, search_terms=["household", "expectations"]),
            InformationNeed(text="firm expectations", role=Role.DEPENDENT, search_terms=["firm", "expectations"]),
        ],
    )
    r = sv.recommender.recommend(profile, SearchFilters(), RecommendOptions(top_datasets=5))
    assert r.primary_recommendation is not None
    assert r.primary_recommendation.kind == "none"
    assert {m.abbreviation for m in r.primary_recommendation.members} == {"SURVEY_HH", "SURVEY_FIRM"}
    assert "Keine dokumentierte Verknüpfungsmöglichkeit" in r.primary_recommendation.connectivity


def test_stepwise_no_triple_expansion_when_pair_fully_covers_needs():
    """Wenn eine Zweierkombination alle Bedarfe vollständig abdeckt, wird kein dritter Datensatz ergänzt."""
    edges = [["ID_A", "ID_B"], ["ID_B", "ID_C"]]
    raw_data = [
        raw_dataset("DS_FDI", name="Foreign Direct Investment", category="Enterprises", identifiers=["ID_A"]),
        raw_dataset("DS_PERF", name="Firm Performance Balance Sheets", category="Enterprises", identifiers=["ID_B"]),
        raw_dataset("DS_EXTRA", name="General Enterprise Registry", category="Enterprises", identifiers=["ID_C"]),
    ]
    sv = _build_test_services(raw_data, edges)

    profile = RequirementProfile(
        research_question="fdi and firm performance balance sheets",
        search_terms=["fdi", "performance"],
        required_information=[
            InformationNeed(text="fdi", search_terms=["fdi"]),
            InformationNeed(text="performance", search_terms=["performance"]),
        ],
    )
    r = sv.recommender.recommend(profile, SearchFilters(), RecommendOptions(top_datasets=5, max_set_size=3))
    assert r.primary_recommendation is not None
    # Hauptempfehlung muss das sparsamere 2er-Paar sein
    assert len(r.primary_recommendation.members) == 2
    assert {m.abbreviation for m in r.primary_recommendation.members} == {"DS_FDI", "DS_PERF"}
    # Es darf keine 3er-Kombination mit DS_EXTRA existieren
    combo_member_counts = [len(c.members) for c in r.combinations]
    assert all(count <= 2 for count in combo_member_counts)


def test_stepwise_triple_expansion_when_pair_leaves_uncovered_need():
    """Wenn eine Zweierkombination einen Bedarf offen lässt und ein dritter Datensatz diesen deckt und verbindet."""
    edges = [["ID_A", "ID_B"], ["ID_B", "ID_C"]]
    raw_data = [
        raw_dataset("DS_CREDIT", name="Bank Credit Statistics", category="Banks", identifiers=["ID_A"]),
        raw_dataset("DS_BALANCE", name="Corporate Balance Sheets", category="Enterprises", identifiers=["ID_B"]),
        raw_dataset("DS_CLIMATE", name="Regional Climate Risk Indicators", category="Other", identifiers=["ID_C"]),
    ]
    sv = _build_test_services(raw_data, edges)

    profile = RequirementProfile(
        research_question="impact of bank credits and firm balance sheets under climate risks",
        search_terms=["credit", "balance", "climate"],
        required_information=[
            InformationNeed(text="credit", search_terms=["credit"]),
            InformationNeed(text="balance", search_terms=["balance"]),
            InformationNeed(text="climate", search_terms=["climate"]),
        ],
    )
    r = sv.recommender.recommend(profile, SearchFilters(), RecommendOptions(top_datasets=5, max_set_size=3))
    assert r.primary_recommendation is not None
    # Die Dreierkombination deckt alle 3 Bedarfe ab und wird als Hauptempfehlung priorisiert
    assert len(r.primary_recommendation.members) == 3
    assert {m.abbreviation for m in r.primary_recommendation.members} == {"DS_CREDIT", "DS_BALANCE", "DS_CLIMATE"}
    assert set(r.primary_recommendation.covered_needs) == {"credit", "balance", "climate"}
    assert r.primary_recommendation.uncovered_needs == []
    # Vollständiger Join-Plan für 3 Datensätze
    assert len(r.primary_recommendation.join_plan) == 2


def test_stepwise_triple_not_expanded_if_third_candidate_is_redundant():
    """Ein dritter Datensatz wird nicht ergänzt, wenn er keinen ungedeckten Bedarf liefert."""
    edges = [["ID_A", "ID_B"], ["ID_B", "ID_C"]]
    raw_data = [
        raw_dataset("DS_CREDIT", name="Bank Credit Statistics", category="Banks", identifiers=["ID_A"]),
        raw_dataset("DS_BALANCE", name="Corporate Balance Sheets", category="Enterprises", identifiers=["ID_B"]),
        # DS_REDUNDANT deckt nur 'credit' ab (bereits durch DS_CREDIT gedeckt), lässt aber 'climate' offen
        raw_dataset("DS_REDUNDANT", name="Supplementary Credit Volume", category="Banks", identifiers=["ID_C"]),
    ]
    sv = _build_test_services(raw_data, edges)

    profile = RequirementProfile(
        research_question="bank credits and corporate balance sheets under climate change",
        search_terms=["credit", "balance", "climate"],
        required_information=[
            InformationNeed(text="credit", search_terms=["credit"]),
            InformationNeed(text="balance", search_terms=["balance"]),
            InformationNeed(text="climate", search_terms=["climate"]),
        ],
    )
    r = sv.recommender.recommend(profile, SearchFilters(), RecommendOptions(top_datasets=5, max_set_size=3))
    assert r.primary_recommendation is not None
    # Keine Dreierkombination mit DS_REDUNDANT, da DS_REDUNDANT den fehlenden Bedarf 'climate' nicht deckt
    for combo in r.combinations:
        assert len(combo.members) <= 2


def test_stepwise_triple_not_formed_if_third_candidate_has_time_conflict():
    """Dreierkombination scheitert bei hartem Zeitkonflikt des dritten Datensatzes."""
    edges = [["ID_A", "ID_B"], ["ID_B", "ID_C"]]
    raw_data = [
        raw_dataset("DS_CREDIT", name="Bank Credit Statistics", category="Banks", identifiers=["ID_A"],
                    start_year=2015, end_year=2020),
        raw_dataset("DS_BALANCE", name="Corporate Balance Sheets", category="Enterprises", identifiers=["ID_B"],
                    start_year=2015, end_year=2020),
        # DS_CLIMATE hat disjunkten Zeitraum 2000-2005 bei zwingendem Zeitraum 2015-2020
        raw_dataset("DS_CLIMATE_OLD", name="Historic Climate Data", category="Other", identifiers=["ID_C"],
                    start_year=2000, end_year=2005),
    ]
    sv = _build_test_services(raw_data, edges)

    profile = RequirementProfile(
        research_question="bank credits, firm balance and climate risks 2015 to 2020",
        search_terms=["credit", "balance", "climate"],
        time_period=TimePeriod(start=2015, end=2020, known=True),
        required_information=[
            InformationNeed(text="credit", search_terms=["credit"]),
            InformationNeed(text="balance", search_terms=["balance"]),
            InformationNeed(text="climate", search_terms=["climate"]),
        ],
    )
    r = sv.recommender.recommend(profile, SearchFilters(), RecommendOptions(top_datasets=5, max_set_size=3))
    assert r.primary_recommendation is not None
    # Dreierkombination mit DS_CLIMATE_OLD ist wegen Zeitkonflikt nicht möglich
    assert len(r.primary_recommendation.members) == 2
    assert {m.abbreviation for m in r.primary_recommendation.members} == {"DS_CREDIT", "DS_BALANCE"}


def test_stepwise_multiple_plausible_pairs_retained_as_alternatives():
    """Mehrere plausible Zweierkombinationen bleiben als Alternativen erhalten."""
    # A verbindet mit B und A verbindet mit C
    edges = [["ID_A", "ID_B"], ["ID_A", "ID_C"]]
    raw_data = [
        raw_dataset("FDI_MAIN", name="Foreign Direct Investment Main", category="Enterprises", identifiers=["ID_A"]),
        raw_dataset("BALANCE_VAR1", name="Firm Balance Sheet Variant 1", category="Enterprises", identifiers=["ID_B"]),
        raw_dataset("BALANCE_VAR2", name="Firm Balance Sheet Variant 2", category="Enterprises", identifiers=["ID_C"]),
    ]
    sv = _build_test_services(raw_data, edges)

    profile = RequirementProfile(
        research_question="foreign direct investment and balance sheet performance",
        search_terms=["investment", "balance"],
        required_information=[
            InformationNeed(text="investment", search_terms=["investment"]),
            InformationNeed(text="balance", search_terms=["balance"]),
        ],
    )
    r = sv.recommender.recommend(profile, SearchFilters(), RecommendOptions(top_datasets=5, max_alternatives=3))
    assert r.primary_recommendation is not None
    all_combos = [r.primary_recommendation] + r.alternatives
    combo_sets = [{m.abbreviation for m in c.members} for c in all_combos]
    # Beide Paare {FDI_MAIN, BALANCE_VAR1} und {FDI_MAIN, BALANCE_VAR2} müssen enthalten sein
    assert {"FDI_MAIN", "BALANCE_VAR1"} in combo_sets
    assert {"FDI_MAIN", "BALANCE_VAR2"} in combo_sets


def test_strict_minimum_size_two_never_returns_single_recommendation():
    """Strikte Durchsetzung der Mindestgröße >= 2: Niemals wird eine Einzelempfehlung ausgegeben."""
    raw_data = [
        raw_dataset("SOLO_A", name="Single Bank Statistics Alpha", category="Banks", identifiers=["ID_A"]),
        raw_dataset("SOLO_B", name="Single Bank Statistics Beta", category="Banks", identifiers=["ID_B"], periodicity="Monthly"),
    ]
    sv = _build_test_services(raw_data)

    profile = RequirementProfile(
        research_question="bank statistics",
        search_terms=["bank", "statistics"],
    )
    r = sv.recommender.recommend(profile, SearchFilters(), RecommendOptions(top_datasets=5))
    if r.primary_recommendation is not None:
        assert len(r.primary_recommendation.members) >= 2
        assert r.primary_recommendation.recommendation_type == "combination"
    for alt in r.alternatives:
        assert len(alt.members) >= 2
        assert alt.recommendation_type == "combination"
    for combo in r.combinations:
        assert len(combo.members) >= 2
        assert combo.recommendation_type == "combination"


def test_no_plausible_pair_returns_empty_combinations_and_caveat():
    """Wenn kein geeignetes Paar gefunden wird, bleibt die Empfehlungsmenge leer (kein Single-Fallback)."""
    # Nur ein einzelner Datensatz vorhanden
    raw_data = [
        raw_dataset("ONLY_ONE", name="Sole Existing Dataset for Capital Markets", category="Other", identifiers=[]),
    ]
    sv = _build_test_services(raw_data)

    profile = RequirementProfile(
        research_question="capital markets",
        search_terms=["capital", "markets"],
    )
    r = sv.recommender.recommend(profile, SearchFilters(), RecommendOptions(top_datasets=5))
    assert r.primary_recommendation is None
    assert r.alternatives == []
    assert r.combinations == []
    # Datensatz verbleibt in der Retrieval-Menge
    assert len(r.datasets) == 1
    assert r.datasets[0].abbreviation == "ONLY_ONE"
    # Entsprechender Hinweis in caveats
    assert any("keine" in c and "Kombination" in c for c in r.caveats)


def test_systematic_evaluation_of_all_pairs_without_greedy_stopping():
    """Systematische Prüfung aller Top-K-Paare (1+2, 1+3, 1+4, 2+3 etc.) ohne vorzeitigen Abbruch."""
    # 4 Datensätze mit unterschiedlichen Verknüpfungswegen
    # 1+2: direct über ID_1
    # 1+3: indirect über ID_1 - ID_3
    # 1+4: unlinked, aber komplementäre Kategorie (Banks vs Households)
    # 2+3: indirect über ID_1 - ID_3
    edges = [["ID_1", "ID_3"]]
    raw_data = [
        raw_dataset("DS_1", name="Credit Registry Core", category="Banks", identifiers=["ID_1"]),
        raw_dataset("DS_2", name="Credit Registry Extension", category="Banks", identifiers=["ID_1"], periodicity="Monthly"),
        raw_dataset("DS_3", name="Firm Balance Registry", category="Enterprises", identifiers=["ID_3"]),
        raw_dataset("DS_4", name="Household Survey Registry", category="Households", identifiers=[]),
    ]
    sv = _build_test_services(raw_data, edges)

    profile = RequirementProfile(
        research_question="credit, firms and households",
        search_terms=["credit", "registry"],
    )
    r = sv.recommender.recommend(profile, SearchFilters(), RecommendOptions(top_datasets=5, max_alternatives=5))
    assert r.primary_recommendation is not None
    all_combos = [r.primary_recommendation] + r.alternatives
    combo_member_sets = [{m.abbreviation for m in c.members} for c in all_combos]

    # Prüfung, dass nicht nur das erste Paar 1+2 gefunden wurde, sondern auch 1+3 und weitere
    assert {"DS_1", "DS_2"} in combo_member_sets
    assert {"DS_1", "DS_3"} in combo_member_sets or {"DS_2", "DS_3"} in combo_member_sets
    # Alle Empfehlungen haben mindestens 2 Mitglieder
    assert all(len(c.members) >= 2 for c in all_combos)
