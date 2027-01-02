"""Datensatzsuche mit wählbarem Verfahren: BM25 (exakte Begriffe), Embeddings (semantische Nähe)
oder beides kombiniert (Fusion per RRF, Standard).

Ablauf:
1. Suchbegriffe aus dem bestätigten Anforderungsprofil (LLM-/Nutzerbegriffe, Synonyme, Konzeptlexikon, Einheiten).
2. Strukturierte Filter (Zeitraum, Periodizität, Identifikatoren, Kategorie) – Ausschlüsse werden mit Grund gemeldet.
3. BM25-Ranking (`backend.core.search.BM25`, eigene Implementierung) über Name, Kategorie, Teilbestände.
4. Semantisches Ranking über Embeddings (falls verfügbar); sonst nur BM25 (`keywords_only`, wird ausgewiesen).
5. Reciprocal Rank Fusion (RRF, k=60): Summe 1/(k+Rang) je Ranking. Der Wert dient nur der Sortierung
   und wird nirgends als Score angezeigt. Er ist keine Qualitätsaussage.
6. Je Datensatz deterministische Metadatenprüfungen (Zeit, Frequenz, Einheit, ...) und eine nachvollziehbare Begründung.

Es gibt keinen Gesamtscore. Der Katalog ist die einzige Quelle für Datensatzinformationen; das LLM erfindet keine.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

from backend.core.catalog import Catalog, Dataset
from backend.core.lexicon import CATEGORY_TO_UNIT, STOPWORDS_DE_EN
from backend.core.question_analysis import tokenize
from backend.core.search import Searcher, normalize_token

from ..models.options import SearchFilters, SearchMethod
from ..models.requirements import PRIORITY_LABELS, Priority, RequirementProfile
from ..models.results import AccessInfo, Check, DatasetCard, ExcludedDataset, Part, RoleHint, Status
from ..models.requirements import ROLE_LABELS
from . import metadata_checks as mc
from .embeddings import EmbeddingIndex
from .research_analyzer import EXTRA_STOPWORDS, concept_terms

log = logging.getLogger("matchmaking.search")

RRF_K = 60
SEMANTIC_TOP = 10  # so viele semantische Treffer gehen in die Fusion
KEYWORD_TOP = 15
COVER_BM25_REL = 0.5  # relativer BM25-Anteil, ab dem ein Datensatz einen Informationsbedarf „abdeckt“
COVER_SEMANTIC_TOP = 3
MAX_NEED_QUERIES = 6
# Begriffe aus als „optional“ eingestuften Angaben ergänzen die Anfrage nur und verdrängen die übrigen nicht: Sie
# kommen zuletzt, nur soweit neu, und höchstens so viele. Das ist eine Begrenzung, keine Gewichtung (BM25 bleibt
# unverändert, jeder Begriff zählt einmal).
MAX_OPTIONAL_TERMS = 4
PRIORITY_ORDER = {Priority.MANDATORY: 0, Priority.PREFERRED: 1, Priority.OPTIONAL: 2}


@dataclass
class SearchOutcome:
    mode: str  # "hybrid" | "keywords_only" | "semantic_only"
    query_terms: list[str]
    cards: list[DatasetCard]
    excluded: list[ExcludedDataset]
    notices: list[str] = field(default_factory=list)
    # Zwischenergebnisse der Suche (Rohwerte je Verfahren, Fusion) nur zur Aufzeichnung im Expertentest (DEV).
    # Sie ändern weder Ranking noch Anzeige und werden nirgends in der Oberfläche gezeigt.
    trace: dict = field(default_factory=dict)


def _tokens(texts: list[str]) -> list[str]:
    """Normalisierte Suchbegriffe ohne Zahlen (Jahre sind Filter, keine Suchbegriffe) und Füllwörter."""
    out: list[str] = []
    for t in texts:
        for tok in tokenize(t):
            n = normalize_token(tok)
            if (len(n) >= 3 and not n.isdigit() and n not in STOPWORDS_DE_EN
                    and n not in EXTRA_STOPWORDS and n not in out):
                out.append(n)
    return out


class DatasetSearch:
    def __init__(self, catalog: Catalog, searcher: Searcher, embeddings: EmbeddingIndex):
        self.catalog = catalog
        self.searcher = searcher
        self.embeddings = embeddings
        self._index = {d.abbreviation: i for i, d in enumerate(catalog.datasets)}

    # ------------------------------------------------------------------ Anfrage
    @staticmethod
    def _priority_texts(profile: RequirementProfile, priority: Priority) -> list[str]:
        """Texte und Suchbegriffe der Informationsbedarfe sowie Texte der Untersuchungsgegenstände einer Priorität."""
        texts: list[str] = []
        for need in profile.required_information:
            if need.priority == priority:
                texts += [need.text, *need.search_terms]
        return texts + [s.text for s in profile.research_subjects if s.priority == priority]

    def build_keyword_terms(self, profile: RequirementProfile) -> list[str]:
        """Suchbegriffe nach Priorität: „zwingend“ bildet den Kern (steht zuerst und wird nie gekürzt), „gewünscht“
        (und die allgemeinen Suchbegriffe/Synonyme) erweitert, „optional“ ergänzt nur und ist gedeckelt
        (`MAX_OPTIONAL_TERMS`). Ohne Prioritätsunterschiede (alles „gewünscht“) entsteht dieselbe Liste wie zuvor."""
        core_texts = self._priority_texts(profile, Priority.MANDATORY)
        extra_texts = profile.search_terms + profile.synonyms + self._priority_texts(profile, Priority.PREFERRED)
        optional_texts = self._priority_texts(profile, Priority.OPTIONAL)
        base = _tokens(core_texts)
        base += [t for t in _tokens(extra_texts) if t not in base]
        # Konzeptlexikon (deutsch -> englische Katalogbegriffe) auf Frage, Gegenstände und Informationen
        lexicon_input = " ".join([profile.research_question, *core_texts, *extra_texts])
        base += [t for t in _tokens(concept_terms(lexicon_input)) if t not in base]
        # Ausdrücklich genannte Datensatzkürzel (exakte Treffer im Katalog) – Tippfehlertoleranz gibt es bewusst nicht.
        question = profile.research_question.lower()
        for d in self.catalog.datasets:
            if re.search(rf"(?<![\w-]){re.escape(d.abbreviation.lower())}(?![\w-])", question):
                base += [t for t in _tokens([d.abbreviation]) if t not in base]
        wanted, _ = mc.requested_units(profile)
        reverse = {u: c for c, u in CATEGORY_TO_UNIT.items()}
        base += [t for t in _tokens([reverse[u] for u in wanted if u in reverse]) if t not in base]
        # Optionale Angaben zuletzt: nur neue Begriffe, gedeckelt; ohne sonstige Begriffe entfällt die Deckelung,
        # damit die Anfrage nicht leer bleibt.
        optional = [t for t in _tokens([*optional_texts, *concept_terms(" ".join(optional_texts))]) if t not in base]
        return base + (optional[:MAX_OPTIONAL_TERMS] if base else optional)

    def _need_queries(self, profile: RequirementProfile) -> list[tuple[str, list[str], str, Priority]]:
        """(Bezeichnung, BM25-Begriffe, Embedding-Text, Priorität) je Informationsbedarf. Zwingende Bedarfe stehen
        zuerst, damit die Begrenzung auf `MAX_NEED_QUERIES` sie nie wegen optionaler Bedarfe verdrängt."""
        out = []
        needs = sorted(profile.required_information, key=lambda n: PRIORITY_ORDER[n.priority])  # stabil
        for need in needs[:MAX_NEED_QUERIES]:
            terms = _tokens([need.text, *need.search_terms, *concept_terms(need.text)])
            text = ". ".join([need.text, ", ".join(need.search_terms)]).strip(". ")
            out.append((need.text, terms, text, need.priority))
        return out

    def _semantic_text(self, profile: RequirementProfile) -> str:
        """Optionale Angaben stehen am Ende, damit die Längenbegrenzung zuerst sie trifft."""
        needs, subjects = profile.required_information, profile.research_subjects
        parts = [profile.research_question]
        parts += [n.text for n in needs if n.priority != Priority.OPTIONAL]
        parts += [s.text for s in subjects if s.priority != Priority.OPTIONAL]
        parts += profile.search_terms[:10]
        parts += [n.text for n in needs if n.priority == Priority.OPTIONAL]
        parts += [s.text for s in subjects if s.priority == Priority.OPTIONAL]
        return " | ".join(p for p in parts if p)[:1500]

    # ------------------------------------------------------------------ Filter
    def _filter(self, profile: RequirementProfile, f: SearchFilters) -> tuple[set[str], dict[str, str]]:
        allowed: set[str] = set()
        excluded: dict[str, str] = {}
        for d in self.catalog.datasets:
            reason = None
            if f.categories and d.category not in f.categories:
                reason = f"Kategorie {d.category} nicht im Filter."
            elif f.periodicities and d.periodicity not in f.periodicities:
                reason = f"Periodizität {d.periodicity} nicht im Filter."
            elif f.identifiers_any and not (set(d.identifiers) & set(f.identifiers_any)):
                reason = "Keiner der gewünschten Identifikatoren im Katalog dokumentiert."
            elif f.apply_time_filter and profile.time_period.priority == Priority.MANDATORY:
                # KO nur für einen zwingenden Zeitraum; sonst bleibt der Datensatz (Status CONFLICT auf der Karte)
                reason = mc.time_exclusion(d, profile.time_period)
                if f.assume_open_end_ongoing and reason and d.time.end_year is None:
                    reason = None
            if reason:
                excluded[d.abbreviation] = reason
            else:
                allowed.add(d.abbreviation)
        return allowed, excluded

    # ------------------------------------------------------------------ Suche
    def search(self, profile: RequirementProfile, filters: SearchFilters | None = None,
               limit: int = 8, method: SearchMethod = "hybrid") -> SearchOutcome:
        """`method`: "bm25" (nur Stichwort), "embedding" (nur Semantik) oder "hybrid" (beides, RRF).

        Bei "hybrid" ohne verfügbare Embeddings gilt der ausgewiesene Fallback auf BM25. Bei ausdrücklich
        gewähltem "embedding" wird nicht stillschweigend auf BM25 gewechselt, sondern darauf hingewiesen.
        """
        filters = filters or SearchFilters()
        allowed, excluded = self._filter(profile, filters)
        use_bm25 = method in ("bm25", "hybrid")
        use_embedding = method in ("embedding", "hybrid")
        terms = self.build_keyword_terms(profile)
        notices: list[str] = []
        bm25 = self.searcher.bm25

        # 1) BM25 (gesamt)
        kw_rank: dict[str, int] = {}
        kw_scored: list[tuple[float, str]] = []
        if use_bm25:
            kw_scored = []
            for abbr in allowed:
                s = bm25.score(terms, self._index[abbr])
                if s > 0:
                    kw_scored.append((s, abbr))
            kw_scored.sort(key=lambda x: (-x[0], x[1]))
            kw_rank = {abbr: r for r, (_, abbr) in enumerate(kw_scored[:KEYWORD_TOP], start=1)}

        # 2) Semantik (gesamt + je Informationsbedarf, ein einziger API-Aufruf)
        needs = self._need_queries(profile)
        sem_rank: dict[str, int] = {}
        sem_queries: list[str] = []
        sem_scored: list[tuple[str, float]] = []
        need_sem_top: list[set[str]] = [set() for _ in needs]
        sem_top = limit if method == "embedding" else SEMANTIC_TOP
        mode = "keywords_only"
        if use_embedding:
            if self.embeddings.configured:
                sem_queries = [self._semantic_text(profile)] + [n[2] for n in needs]
                ranked = self.embeddings.rank(sem_queries, allowed)
                if ranked:
                    mode = "hybrid" if use_bm25 else "semantic_only"
                    sem_scored = ranked[0][:sem_top]
                    sem_rank = {abbr: r for r, (abbr, _) in enumerate(ranked[0][:sem_top], start=1)}
                    need_sem_top = [{abbr for abbr, _ in lst[:COVER_SEMANTIC_TOP]} for lst in ranked[1:]]
                elif use_bm25:
                    notices.append("Die semantische Suche war nicht erreichbar; es wurde nur die Stichwortsuche "
                                   "(BM25) verwendet.")
                else:
                    notices.append("Die semantische Suche war nicht erreichbar. Bitte später erneut versuchen oder "
                                   "ein anderes Suchverfahren wählen.")
            elif use_bm25:
                notices.append("Semantische Suche nicht aktiv (kein OpenAI-API-Key): Es wurde nur die "
                               "Stichwortsuche (BM25) mit Fachbegriff-Erweiterung verwendet.")
            else:
                notices.append("Semantische Suche nicht aktiv (kein OpenAI-API-Key). Bitte ein anderes "
                               "Suchverfahren wählen.")
        if use_bm25 and not terms:
            notices.append("Aus dem Anforderungsprofil konnten keine Suchbegriffe abgeleitet werden. "
                           "Bitte ergänzen Sie Informationen oder Suchbegriffe.")

        # 3) Fusion (RRF) nur zur Sortierung; bei nur einem Verfahren entspricht sie dessen Rangfolge
        fused: dict[str, float] = {}
        for ranking in (kw_rank, sem_rank):
            for abbr, r in ranking.items():
                fused[abbr] = fused.get(abbr, 0.0) + 1.0 / (RRF_K + r)
        order = sorted(fused, key=lambda a: (-fused[a], a))[:limit]

        # 4) Abdeckung je Informationsbedarf (nur mit den gewählten Verfahren)
        coverage = self._coverage(needs, need_sem_top, allowed if use_bm25 else set())

        # Stichwortbegriffe nur anzeigen, wenn sie zur Suche beigetragen haben
        shown_terms = terms if use_bm25 else []
        cards = [self._card(i, self.catalog[abbr], profile, filters, kw_rank.get(abbr), sem_rank.get(abbr),
                            shown_terms, coverage.get(abbr, []), sem_top)
                 for i, abbr in enumerate(order, start=1)]
        ex = [ExcludedDataset(abbreviation=a, name=self.catalog[a].name, reason=r) for a, r in sorted(excluded.items())]
        trace = {
            "method_requested": method, "method_effective": mode, "rrf_k": RRF_K, "limit": limit,
            "candidates_after_filter": len(allowed), "query_terms": terms,
            "keyword_ranking": [{"rank": r, "abbreviation": a, "bm25": round(s, 6)}
                                for r, (s, a) in enumerate(kw_scored[:KEYWORD_TOP], start=1)],
            "semantic_model": self.embeddings.model_name if sem_queries else None, "semantic_queries": sem_queries,
            "semantic_ranking": [{"rank": r, "abbreviation": a, "similarity": round(s, 6)}
                                 for r, (a, s) in enumerate(sem_scored, start=1)],
            "need_queries": [{"need": n[0], "terms": n[1], "priority": n[3].value} for n in needs],
            "fusion": [{"abbreviation": a, "rrf_sum": round(fused[a], 8), "keyword_rank": kw_rank.get(a),
                        "semantic_rank": sem_rank.get(a), "selected": a in order}
                       for a in sorted(fused, key=lambda x: (-fused[x], x))],
        }
        return SearchOutcome(mode, terms, cards, ex, notices, trace)

    def _coverage(self, needs, need_sem_top: list[set[str]], allowed: set[str]) -> dict[str, list[tuple[str, str]]]:
        """Je Datensatz: Informationsbedarfe (Bezeichnung, Priorität), die er laut Textindiz thematisch adressieren
        könnte. Das ist Relevanz, kein Beleg für eine Variable (siehe `mc.variables_check`); die Priorität des Bedarfs
        ändert nichts an dieser Bewertung, sie benennt nur, welche Art von Bedarf adressiert wird."""
        cov: dict[str, list[tuple[str, str]]] = {}
        bm25 = self.searcher.bm25
        for n, (label, terms, _, priority) in enumerate(needs):
            scores = {a: bm25.score(terms, self._index[a]) for a in allowed} if terms else {}
            top = max(scores.values(), default=0.0)
            hits = {a for a, s in scores.items() if top > 0 and s >= COVER_BM25_REL * top}
            hits |= need_sem_top[n] if n < len(need_sem_top) else set()
            for a in hits:
                cov.setdefault(a, []).append((label, priority.value))
        return cov

    # ------------------------------------------------------------------ Karten
    def _card(self, rank: int, ds: Dataset, profile: RequirementProfile, filters: SearchFilters,
              kw: int | None, sem: int | None, terms: list[str], covers: list[tuple[str, str]],
              sem_top: int = SEMANTIC_TOP) -> DatasetCard:
        doc_terms = set(self.searcher.bm25.docs[self._index[ds.abbreviation]])
        matched = sorted({t for t in terms if t in doc_terms})
        found_by = [m for m, v in (("keywords", kw), ("semantic", sem)) if v is not None]
        time_chk, _ = mc.time_check([ds.time], profile.time_period, filters.assume_open_end_ongoing)
        checks = [
            time_chk,
            mc.frequency_check(ds, profile.frequency),
            mc.unit_check(ds, profile),
            mc.geography_check(ds, profile),
            mc.identifier_check(ds, self.catalog.graph.nodes),
            mc.variables_check(ds),
        ]
        why: list[str] = []
        if matched:
            why.append("Textliche Übereinstimmung im Katalog (Name, Kategorie, Teilbestände) bei: "
                       + ", ".join(matched[:8]) + ".")
        if sem is not None:
            why.append("Inhaltlich nah an der Fragestellung laut semantischer Suche"
                       + (f" (Rang {sem} von {sem_top} betrachteten)." if sem else "."))
        labels = [c[0] for c in covers]
        if labels:
            if len({n.priority for n in profile.required_information}) > 1:  # nur bei unterschiedlichen Prioritäten
                groups = [f"{PRIORITY_LABELS[p].lower()}: " + "; ".join(lbl for lbl, q in covers if q == p)
                          for p in Priority if any(q == p for _, q in covers)]
                why.append("Deckt möglicherweise folgende Informationen ab (" + ", ".join(groups) + ").")
            else:
                why.append("Deckt möglicherweise folgende Informationen ab: " + "; ".join(labels) + ".")
        if time_chk.status == Status.CONFLICT and profile.time_period.priority != Priority.MANDATORY:
            why.append("Der gesuchte Zeitraum ist nicht als zwingend eingestuft: Der Datensatz bleibt trotz "
                       "fehlender dokumentierter Überschneidung sichtbar.")
        unit = CATEGORY_TO_UNIT.get(ds.category)
        if unit:
            why.append(f"Kategorie {ds.category} (Beobachtungseinheit voraussichtlich: {unit}).")
        roles = self._roles(profile, labels)
        missing = [c.label + ": " + c.detail for c in checks if c.status == Status.UNKNOWN and c.key != "variables"]
        missing.append("Variablenverzeichnis, Beobachtungszahlen und Missing Values sind im Katalog nicht dokumentiert.")
        return DatasetCard(
            rank=rank, abbreviation=ds.abbreviation, name=ds.name, category=ds.category,
            periodicity=ds.periodicity, time_label=ds.time.describe(), start_year=ds.time.start_year,
            end_year=ds.time.end_year, end_documented=ds.time.end_year is not None,
            identifiers=list(ds.identifiers), identifier_forms=list(ds.identifier_availabilities),
            access=AccessInfo(access_type=ds.access_type, available_to=ds.available_to,
                              registration=ds.required_registration, personal_data=ds.contains_personal_information),
            url=ds.url, parts=[Part(abbreviation=p.get("abbreviation", ""), description=p.get("description", ""))
                               for p in ds.parts],
            found_by=found_by, keyword_rank=kw, semantic_rank=sem, matched_terms=matched[:12],
            why=why, covers=labels, covers_priorities={label: q for label, q in covers}, roles=roles,
            checks=checks, missing_info=missing)

    @staticmethod
    def _roles(profile: RequirementProfile, covered: list[str]) -> list[RoleHint]:
        """Rollen nur, wenn das LLM sie für den Informationsbedarf ableiten konnte und der Datensatz ihn abdeckt."""
        hints: list[RoleHint] = []
        for need in profile.required_information:
            if need.text in covered and need.role.value in ROLE_LABELS:
                hints.append(RoleHint(role=need.role.value, label=ROLE_LABELS[need.role.value], via=need.text))
        return hints
