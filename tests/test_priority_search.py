"""Prioritäten in Schritt 2 (Datensatzsuche): Suchbegriffe (Kern/Erweiterung/Deckelung), Vorfilterung (KO nur bei
zwingender Anforderung), thematische Bedarfsabdeckung und Metadatenprüfungen bei unbekannten Angaben."""

from __future__ import annotations

import json

from backend.config import Settings
from backend.container import build_services
from backend.models.options import RecommendOptions, SearchFilters
from backend.models.requirements import (
    InformationNeed, Item, Priority, RequirementProfile, TimePeriod,
)
from backend.models.results import Status
from backend.services.dataset_search import MAX_OPTIONAL_TERMS, MAX_NEED_QUERIES
from tests.conftest import raw_dataset
from tests.test_backend_search import FakeEmbedder, _search, profile

MAND, PREF, OPT = Priority.MANDATORY, Priority.PREFERRED, Priority.OPTIONAL


def need(text: str, priority: Priority, terms: list[str] | None = None) -> InformationNeed:
    return InformationNeed(text=text, priority=priority, search_terms=terms or [])


# --------------------------------------------------------------------------- Suchbegriffe
def test_mandatory_terms_form_the_core_and_optional_terms_are_capped(catalog):
    s, _ = _search(catalog, None)
    optional = need("alpha", OPT, ["bravo", "charlie", "delta", "echo", "foxtrot", "golf"])
    p = profile(research_question="credit", required_information=[optional, need("credit volume", MAND, ["lending"])])
    terms = s.build_keyword_terms(p)
    assert terms[:3] == ["credit", "volume", "lending"]  # Kern zuerst, obwohl der optionale Bedarf vorn steht
    extras = [t for t in terms if t in {"alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf"}]
    assert len(extras) == MAX_OPTIONAL_TERMS and terms[-MAX_OPTIONAL_TERMS:] == extras  # nur auffüllend, am Ende
    assert extras == ["alpha", "bravo", "charlie", "delta"]  # Reihenfolge der Angabe, keine Gewichtung


def test_optional_terms_do_not_displace_or_duplicate_core_terms(catalog):
    s, _ = _search(catalog, None)
    p = profile(research_question="credit", required_information=[
        need("credit volume", MAND, ["lending"]), need("lending", OPT, ["credit", "alpha"])])
    terms = s.build_keyword_terms(p)
    assert len(terms) == len(set(terms))  # Duplikate zählen nicht mehrfach
    assert terms[:3] == ["credit", "volume", "lending"] and terms.count("alpha") == 1


def test_optional_only_profile_still_yields_a_query(catalog):
    s, _ = _search(catalog, None)
    many = ["alpha", "bravo", "charlie", "delta", "echo", "foxtrot"]
    p = profile(research_question="the", required_information=[need("alpha", OPT, many[1:])])
    assert s.build_keyword_terms(p) == many  # ohne andere Begriffe entfällt die Deckelung


def test_terms_are_unchanged_without_priority_differences(catalog):
    s, _ = _search(catalog, None)
    # alles „gewünscht“ (Vorgabe, Regelanalyse, manuelle Profile): Reihenfolge und Inhalt wie zuvor
    p = profile(research_question="credit", search_terms=["lending"], synonyms=["bank"],
                required_information=[need("loan volume", PREF, ["alpha"])],
                research_subjects=[Item(text="flood", priority=PREF)])
    assert s.build_keyword_terms(p)[:7] == ["lending", "bank", "loan", "volume", "alpha", "flood", "credit"]


def test_optional_needs_do_not_displace_mandatory_need_queries(catalog):
    s, _ = _search(catalog, None)
    needs = [need(f"optional{n}", OPT) for n in range(MAX_NEED_QUERIES)] + [need("central", MAND)]
    queries = s._need_queries(profile(required_information=needs))
    assert len(queries) == MAX_NEED_QUERIES
    assert queries[0][0] == "central" and queries[0][3] == MAND


def test_semantic_text_puts_optional_information_last(catalog):
    s, _ = _search(catalog, FakeEmbedder())
    p = profile(research_question="credit", required_information=[need("opt-info", OPT), need("main-info", MAND)],
                search_terms=["terms"])
    text = s._semantic_text(p)
    assert text.index("main-info") < text.index("terms") < text.index("opt-info")


# --------------------------------------------------------------------------- Vorfilterung
def _catalog_with_time(make_catalog):
    return make_catalog([
        raw_dataset("OLD", name="Credit old", start_year=1990, end_year=1999),
        raw_dataset("OPEN", name="Credit open", start_year=2000),  # Ende nicht dokumentiert
    ])


def test_non_mandatory_period_never_excludes_but_stays_visible_as_conflict(make_catalog):
    s, _ = _search(_catalog_with_time(make_catalog), None)
    for priority in (PREF, OPT):
        p = profile(research_question="credit", search_terms=["credit"],
                    time_period=TimePeriod(start=2005, end=2010, priority=priority))
        out = s.search(p)
        assert not out.excluded
        old = next(c for c in out.cards if c.abbreviation == "OLD")
        assert next(c for c in old.checks if c.key == "time").status == Status.CONFLICT
        assert any("nicht als zwingend eingestuft" in w for w in old.why)


def test_mandatory_period_excludes_only_documented_non_overlap(make_catalog):
    s, _ = _search(_catalog_with_time(make_catalog), None)
    p = profile(research_question="credit", search_terms=["credit"],
                time_period=TimePeriod(start=2005, end=2010, priority=MAND))
    out = s.search(p)
    assert {e.abbreviation for e in out.excluded} == {"OLD"}
    open_card = next(c for c in out.cards if c.abbreviation == "OPEN")
    assert next(c for c in open_card.checks if c.key == "time").status == Status.UNKNOWN  # Ende nicht dokumentiert
    # nur mit ausdrücklicher Annahme gilt das Ende als offen
    out2 = s.search(p, SearchFilters(assume_open_end_ongoing=True))
    assert next(c for c in out2.cards if c.abbreviation == "OPEN").checks[0].status == Status.OK


def test_unknown_metadata_never_excludes_even_for_mandatory_requirements(make_catalog):
    cat = make_catalog([raw_dataset("BARE", name="Credit bare")])  # keine Identifikatoren, kein Raum, keine Variablen
    s, _ = _search(cat, None)
    p = profile(
        research_question="credit", search_terms=["credit"],
        geographic_scope=[Item(text="Germany", priority=MAND)],
        observation_units=[Item(text="Banken", priority=MAND)],
        linkage_requirements=[Item(text="Bankidentifikator", priority=MAND)],
        required_information=[need("credit", MAND)])
    out = s.search(p)
    assert not out.excluded and [c.abbreviation for c in out.cards] == ["BARE"]
    statuses = {c.key: c.status for c in out.cards[0].checks}
    assert statuses["geography"] == Status.UNKNOWN and statuses["variables"] == Status.UNKNOWN
    assert statuses["identifiers"] == Status.UNKNOWN  # Katalog schweigt: weder Konflikt noch Nichterfüllung


def test_preferred_and_optional_mismatches_do_not_knock_out(make_catalog):
    cat = make_catalog([raw_dataset("OLD", name="Credit old", start_year=1990, end_year=1999)])
    s, _ = _search(cat, None)
    p = profile(research_question="credit", search_terms=["credit"],
                time_period=TimePeriod(start=2005, end=2010, priority=PREF),
                observation_units=[Item(text="Haushalte", priority=OPT)],
                geographic_scope=[Item(text="Germany", priority=PREF)])
    out = s.search(p)
    assert out.cards and not out.excluded


# --------------------------------------------------------------------------- Empfehlung
def _services(tmp_path, datasets):
    d = tmp_path / "d.json"
    d.write_text(json.dumps(datasets))
    m = tmp_path / "m.json"
    m.write_text("[]")
    return build_services(Settings(openai_api_key=None, datasets_path=d, mapping_path=m), use_openai=False)


def test_time_conflict_drops_single_only_for_mandatory_period(tmp_path):
    sv = _services(tmp_path, [raw_dataset("OLD1", name="Credit old one", start_year=1990, end_year=1999, identifiers=["I"], periodicity="Annual"),
                              raw_dataset("OLD2", name="Credit old two", start_year=1990, end_year=1999, identifiers=["I"], periodicity="Monthly")])
    opts = RecommendOptions(min_set_size=2)

    def members(priority):
        p = RequirementProfile(research_question="credit", search_terms=["credit"],
                               time_period=TimePeriod(start=2005, end=2010, priority=priority))
        r = sv.recommender.recommend(p, SearchFilters(apply_time_filter=False), opts)
        return [m.abbreviation for c in r.combinations for m in c.members], r

    assert members(MAND)[0] == []
    kept, r = members(PREF)
    assert set(kept) == {"OLD1", "OLD2"} and r.combinations[0].checks[0].status == Status.CONFLICT  # sichtbar, Status bleibt


def test_datasets_with_mutually_disjoint_periods_are_not_combined_for_any_priority(tmp_path):
    sv = _services(tmp_path, [raw_dataset("A", name="Credit a", start_year=1990, end_year=1999, identifiers=["I"]),
                              raw_dataset("B", name="Credit b", start_year=2005, end_year=2010, identifiers=["I"])])
    p = RequirementProfile(research_question="credit", search_terms=["credit"],
                           time_period=TimePeriod(start=1995, end=2008, priority=PREF))
    r = sv.recommender.recommend(p, SearchFilters(apply_time_filter=False), RecommendOptions(min_set_size=2))
    assert r.combinations == []


def test_mandatory_coverage_is_shown_by_priority_without_claiming_variables(tmp_path):
    sv = _services(tmp_path, [raw_dataset("CRE", name="Credit register", identifiers=["I1"]),
                              raw_dataset("FLO", name="Flood hazard", identifiers=["I1"], category="Other")])
    p = RequirementProfile(research_question="credit flood", required_information=[
        need("credit", MAND), need("flood", OPT)])
    r = sv.recommender.recommend(p, options=RecommendOptions(search_method="bm25"))
    cards = {c.abbreviation: c for c in r.datasets}
    assert cards["CRE"].covers_priorities == {"credit": "mandatory"}
    assert cards["FLO"].covers_priorities == {"flood": "optional"}
    assert any("zwingend: credit" in w for w in cards["CRE"].why)
    assert any("optional: flood" in w for w in cards["FLO"].why)
    variables = next(c for c in cards["CRE"].checks if c.key == "variables")
    assert variables.status == Status.UNKNOWN  # Relevanz ist kein Beleg für eine dokumentierte Variable
    assert r.combinations[0].members[0].abbreviation == "CRE"  # zwingender Bedarf zuerst in der Anzeigereihenfolge


def test_coverage_text_is_unchanged_when_all_needs_share_one_priority(tmp_path):
    sv = _services(tmp_path, [raw_dataset("CRE", name="Credit register")])
    p = RequirementProfile(research_question="credit", required_information=[need("credit", PREF)])
    card = sv.recommender.recommend(p, options=RecommendOptions(search_method="bm25")).datasets[0]
    assert "Deckt möglicherweise folgende Informationen ab: credit." in card.why
