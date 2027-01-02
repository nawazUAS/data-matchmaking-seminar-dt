"""Recommendation Service: führt Suche und Kombinationserkennung zu überschaubaren Vorschlägen zusammen.

Kein Gesamtscore, keine „beste Kombination“. Die Reihenfolge der Vorschläge ist eine Anzeigehilfe
(Verknüpfungsart, Mapping-Schritte, zeitlicher Status, Komplementarität, Suchrang) und kein Qualitätsurteil.
Die Entscheidung über die Datengrundlage trifft der Forschende.

Es werden nur Kombinationen mit dokumentierter Verknüpfungsmöglichkeit und ohne dokumentierten zeitlichen
Widerspruch vorgeschlagen. Übrige relevante Datensätze erscheinen unter „Weitere relevante Datensätze“ und
sind damit ausdrücklich nicht ausgeschlossen.
"""

from __future__ import annotations

from itertools import combinations

from backend.core.recommendation import find_indistinguishable

from ..models.options import RecommendOptions, SearchFilters
from ..models.requirements import Priority, RequirementProfile, TimePeriod
from ..models.results import (
    Check,
    Combination,
    CompatibilitySummary,
    DatasetCard,
    EmpiricalEvidence,
    FurtherDataset,
    Member,
    RecommendationResponse,
    Status,
    SuitabilitySummary,
)
from . import metadata_checks as mc
from .compatibility_engine import EMPIRICAL_UNKNOWN, CompatibilityEngine
from .dataset_search import DatasetSearch
from .metadata_checks import FREQ_RANK, STATUS_SEVERITY

HINT_DECISION = (
    "Diese Ausgabe ist eine Entscheidungsunterstützung auf Basis der Katalog-Metadaten. "
    "Die finale Auswahl der Datengrundlage trifft der Forschende."
)
HINT_LINK = (
    "Eine dokumentierte Verknüpfungsmöglichkeit ist keine nachgewiesene Verknüpfung: Es wurden keine "
    "Rohdaten verknüpft und keine Match Rates berechnet."
)
HINT_NONE = (
    "Fehlende dokumentierte Verknüpfungen bedeuten nicht, dass eine Kombination grundsätzlich unmöglich "
    "ist (z. B. über Hilfsmerkmale oder Record Linkage); sie ist nur anhand der Metadaten nicht erkennbar."
)

_LINK_ORDER = {"direct": 0, "indirect": 1, "none": 2}
_TIME_ORDER = {
    Status.OK: 0,
    Status.LIMITED: 1,
    Status.UNKNOWN: 2,
    Status.NOT_EVALUATED: 2,
    Status.CONFLICT: 3,
}
LETTERS = "ABCDEFGHIJ"


def _note(trace: dict | None, stage: str, members, reason: str) -> None:
    """Hält einen verworfenen Kandidaten nur für die Aufzeichnung im Expertentest fest (ändert nichts am Ergebnis)."""
    if trace is not None:
        trace.setdefault("rejected", []).append({"stage": stage, "members": list(members), "reason": reason})


class RecommendationService:
    def __init__(self, search: DatasetSearch, engine: CompatibilityEngine):
        self.search = search
        self.engine = engine
        self.catalog = search.catalog
        self._twins = {tuple(sorted(p)) for p in find_indistinguishable(self.catalog)}

    def recommend(
        self,
        profile: RequirementProfile,
        filters: SearchFilters | None = None,
        options: RecommendOptions | None = None,
        trace: dict | None = None,
    ) -> RecommendationResponse:
        """`trace` (optional) sammelt Zwischenergebnisse für die Aufzeichnung im Expertentest (DEV); es beeinflusst
        weder Suche noch Kombinationen noch die Antwort."""
        filters = filters or SearchFilters()
        options = options or RecommendOptions()
        outcome = self.search.search(
            profile, filters, limit=options.top_datasets, method=options.search_method
        )
        if trace is not None:
            trace["search"] = outcome.trace
        cards = {c.abbreviation: c for c in outcome.cards}
        ids = [c.abbreviation for c in outcome.cards]

        primary, alts, linked = self._combinations(
            ids, cards, profile, filters, options, trace
        )
        combos = ([primary] if primary else []) + alts
        for c in combos:
            for m in c.members:
                m.time_label = mc.span_label(self.catalog[m.abbreviation].time, filters.assume_open_end_ongoing)
        in_combo = {m.abbreviation for c in combos for m in c.members}
        further = [
            self._further(cards[a], a in linked) for a in ids if a not in in_combo
        ]

        caveats = [HINT_DECISION, HINT_LINK, HINT_NONE]
        if filters.assume_open_end_ongoing:
            caveats.append(
                "Annahme aktiv: Datensätze ohne end_year gelten als laufend (im Katalog nicht belegt)."
            )
        for a, b in sorted(self._twins):
            if a in cards or b in cards:
                caveats.append(
                    f"{a} und {b} sind anhand der Katalog-Metadaten nicht unterscheidbar; die Wahl der "
                    "Variante ist aus den Metadaten nicht entscheidbar. Sie werden nicht miteinander kombiniert."
                )
        if outcome.excluded:
            caveats.append(
                f"{len(outcome.excluded)} Datensatz/Datensätze wurden durch Filter ausgeschlossen "
                "(Gründe siehe Liste)."
            )
        if primary is None and outcome.cards:
            caveats.append(
                "Unter den gefundenen Datensätzen wurde keine Kombination mit dokumentierter "
                "Verknüpfungsmöglichkeit erkannt. Die Datensätze können einzeln relevant bleiben."
            )

        unknowns = [
            "Variablenverfügbarkeit, Füllgrad und Population je Datensatz sind im Katalog nicht dokumentiert.",
            "Räumliche Abdeckung ist im Katalog nicht als Feld dokumentiert.",
            EMPIRICAL_UNKNOWN,
        ] + [
            q.question for q in profile.open_questions if not profile.is_known(q.field)
        ]
        return RecommendationResponse(
            search_mode=outcome.mode,
            query_terms=outcome.query_terms,
            datasets=outcome.cards,
            excluded=outcome.excluded,
            primary_recommendation=primary,
            alternatives=alts,
            combinations=combos,
            further_datasets=further,
            caveats=caveats,
            unknowns=unknowns,
            notices=outcome.notices,
        )

    # ------------------------------------------------------------------ Kombinationen
    def _time_knockout(
        self, status: Status, members: list[str], profile: RequirementProfile, assume_open: bool, linked: bool
    ) -> bool:
        """Ob ein zeitlicher Widerspruch die Auswahl ausschließt. Das gilt nur für einen zwingenden Zeitraum oder
        wenn sich die Datensätze untereinander widersprechen (Verknüpfung dann nicht möglich). Verfehlt nur ein
        nicht zwingender Zeitraum, bleibt die Auswahl mit dem Status CONFLICT sichtbar."""
        if status != Status.CONFLICT:
            return False
        period = profile.time_period
        if not period.known or period.priority == Priority.MANDATORY:
            return True
        spans = [self.catalog[m].time for m in members]
        own, _ = mc.time_check(spans, TimePeriod(), assume_open, linked=linked)
        return own.status == Status.CONFLICT

    def _combinations(
        self,
        ids: list[str],
        cards: dict[str, DatasetCard],
        profile: RequirementProfile,
        filters: SearchFilters,
        options: RecommendOptions,
        trace: dict | None = None,
    ) -> tuple[Combination | None, list[Combination], set[str]]:
        pair_cache: dict[tuple[str, str], object] = {}

        def pair(a: str, b: str):
            key = (a, b) if (a, b) in pair_cache else ((b, a) if (b, a) in pair_cache else (a, b))
            if key not in pair_cache:
                pair_cache[key] = self.engine.pair(
                    a, b, profile, filters.assume_open_end_ongoing
                )
            return pair_cache[key]

        candidates: list[tuple[tuple, Combination]] = []
        linked: set[str] = set()
        # Zwingende Informationsbedarfe: ihre Abdeckung steht in der Anzeigereihenfolge vor der Gesamtzahl.
        mandatory = {n.text for n in profile.required_information if n.priority == Priority.MANDATORY}
        all_required_needs = [need.text for need in profile.required_information]

        def compat_order(combo: Combination) -> tuple[int, int]:
            if combo.kind == "direct":
                return (0, 0)
            if combo.kind == "indirect":
                steps = (
                    combo.max_mapping_steps
                    if combo.max_mapping_steps is not None
                    else 1
                )
                return (1, steps)
            return (2, 0)

        # -------------------------------------------------------------
        # Schritt 1: Zweierkombinationen als Ausgangspunkt (systematisch alle Paare)
        # -------------------------------------------------------------
        suitable_pairs: list[tuple[tuple[str, str], Combination, set[str]]] = []

        if options.max_set_size >= 2:
            for a, b in combinations(ids, 2):
                if tuple(sorted((a, b))) in self._twins:
                    _note(trace, "pair", (a, b), "In den Katalog-Metadaten nicht unterscheidbar; wird nicht kombiniert.")
                    continue

                p_info = pair(a, b)
                plan, comps = self.engine.join_plan([a, b], [p_info])
                is_connected = len(comps) == 1

                checks = self.engine.set_checks(
                    [a, b],
                    profile,
                    filters.assume_open_end_ongoing,
                    linked=is_connected,
                )
                time_status = checks[0].status
                if self._time_knockout(
                    time_status, [a, b], profile, filters.assume_open_end_ongoing, is_connected
                ):
                    _note(trace, "pair", (a, b), "Zeitlicher Widerspruch (K.-o.): " + checks[0].detail)
                    continue

                covers_a = set(cards[a].covers)
                covers_b = set(cards[b].covers)
                all_covers = covers_a | covers_b
                covered_count = len(all_covers)
                complementary = self._complementary((a, b), cards)

                roles_present = {r.role for m in (a, b) for r in cards[m].roles}
                has_comp_roles = (
                    "dependent" in roles_present and "explanatory" in roles_present
                )

                # Inkrementeller Informationsbeitrag:
                # Prüfe, welchen zusätzlichen Nutzen jeder Partner liefert
                gain_b_given_a = covers_b - covers_a
                gain_a_given_b = covers_a - covers_b
                has_mutual_gain = bool(gain_b_given_a and gain_a_given_b)
                has_any_incremental_gain = bool(gain_b_given_a or gain_a_given_b)

                if is_connected:
                    linked.update([a, b])
                    max_steps = max((s.mapping_steps for s in plan), default=0)
                else:
                    # Fehlender Identifier-Pfad ist kein Ausschlussgrund:
                    # Wenn beide eigenständig relevant sind (in Top-K) und sich inhaltlich sinnvoll ergänzen
                    # (komplementäre Rollen, unterschiedliche Bedarfe, verschiedene Kategorien/Perspektiven).
                    distinct_covers = len(all_covers) > 0 and any(
                        all_covers - c for c in [covers_a, covers_b]
                    )
                    if all_required_needs:
                        if not (has_comp_roles or (complementary and distinct_covers) or cards[a].category != cards[b].category or covers_a != covers_b):
                            _note(trace, "pair", (a, b), "Keine dokumentierte Verknüpfung und keine erkennbare Ergänzung.")
                            continue
                    else:
                        if not (has_comp_roles or cards[a].category != cards[b].category or (distinct_covers and complementary)):
                            _note(trace, "pair", (a, b), "Keine dokumentierte Verknüpfung und keine erkennbare Ergänzung.")
                            continue
                    max_steps = None

                combo = self._build(
                    (a, b),
                    [p_info],
                    plan,
                    max_steps,
                    checks,
                    cards,
                    profile,
                    is_connected=is_connected,
                )
                if combo is None:
                    _note(trace, "pair", (a, b), "Es konnte keine Kombination aufgebaut werden.")
                    continue

                # Ranking-Kriterien:
                # 1. Zwingende Bedarfsabdeckung (-len(mandatory & all_covers))
                # 2. Gesamte Bedarfsabdeckung (-covered_count)
                # 3. Gegenseitiger inkrementeller Informationsbeitrag (0 = beide steuern exklusive Bedarfe bei, 1 = einer steuert neuen Bedarf bei, 2 = keine neuen Bedarfe)
                # 4. Rollen- und Perspektivenkomplementarität (0 = komplementäre Rollen/Kategorien, 1 = gleichartig)
                # 5. Zeitlicher Status (OK < LIMITED < UNKNOWN)
                # 6. Kompatibilitätsordnung (direct < indirect (nach Schritten) < none)
                # 7. Mengengröße (2)
                # 8. Summe der Einzelränge
                comp_gain_rank = 0 if has_mutual_gain else (1 if has_any_incremental_gain else 2)
                comp_role_cat_rank = 0 if (has_comp_roles or cards[a].category != cards[b].category) else (0 if complementary else 1)

                key = (
                    -len(mandatory & all_covers),
                    -covered_count,
                    comp_gain_rank,
                    comp_role_cat_rank,
                    _TIME_ORDER[time_status],
                    compat_order(combo),
                    2,
                    cards[a].rank + cards[b].rank,
                    (a, b),
                )
                candidates.append((key, combo))
                suitable_pairs.append(((a, b), combo, all_covers))

        # -------------------------------------------------------------
        # Schritt 2: Nachgelagerte Prüfung für Dreierkombinationen
        # -------------------------------------------------------------
        if options.max_set_size >= 3 and suitable_pairs:
            seen_triples: set[frozenset[str]] = set()

            for (a, b), pair_combo, pair_covers in suitable_pairs:
                # Ermittle ungedeckte Bedarfe der 2er-Kombination
                if all_required_needs:
                    uncovered = [n for n in all_required_needs if n not in pair_covers]
                    if not uncovered:
                        # 2er-Kombination deckt bereits alle Bedarfe vollständig ab.
                        # Ein dritter Datensatz ist nicht erforderlich.
                        continue
                    uncovered_set = set(uncovered)
                else:
                    uncovered_set = None

                # Suche unter den verbleibenden Einzelkandidaten nach einem 3. Datensatz C
                for c in ids:
                    if c == a or c == b:
                        continue
                    if tuple(sorted((a, c))) in self._twins or tuple(sorted((b, c))) in self._twins:
                        continue

                    triple_set = frozenset([a, b, c])
                    if triple_set in seen_triples:
                        continue

                    c_covers = set(cards[c].covers)

                    # Prüfe, ob C einen relevanten ungedeckten Bedarf liefert
                    if uncovered_set is not None:
                        # C muss mindestens einen der bisher ungedeckten Bedarfe abdecken
                        if not (c_covers & uncovered_set):
                            continue
                    else:
                        roles_ab = {r.role for m in (a, b) for r in cards[m].roles}
                        roles_c = {r.role for r in cards[c].roles}
                        new_role = ("dependent" in roles_c and "dependent" not in roles_ab) or (
                            "explanatory" in roles_c and "explanatory" not in roles_ab
                        )
                        new_cat = cards[c].category not in {cards[a].category, cards[b].category}
                        if not (new_role or (new_cat and c_covers)):
                            continue

                    members = (a, b, c)
                    pairs_3 = [pair(a, b), pair(a, c), pair(b, c)]
                    plan_3, comps_3 = self.engine.join_plan(list(members), pairs_3)
                    is_connected_3 = len(comps_3) == 1

                    checks_3 = self.engine.set_checks(
                        list(members),
                        profile,
                        filters.assume_open_end_ongoing,
                        linked=is_connected_3,
                    )
                    time_status_3 = checks_3[0].status
                    if self._time_knockout(
                        time_status_3, list(members), profile, filters.assume_open_end_ongoing, is_connected_3
                    ):
                        _note(trace, "triple", members, "Zeitlicher Widerspruch (K.-o.): " + checks_3[0].detail)
                        continue

                    all_covers_3 = pair_covers | c_covers
                    covered_count_3 = len(all_covers_3)
                    complementary_3 = self._complementary(members, cards)

                    roles_present_3 = {r.role for m in members for r in cards[m].roles}
                    has_comp_roles_3 = (
                        "dependent" in roles_present_3 and "explanatory" in roles_present_3
                    )

                    if is_connected_3:
                        linked.update(members)
                        max_steps_3 = max((s.mapping_steps for s in plan_3), default=0)
                    else:
                        if all_required_needs:
                            member_covers_3 = [set(cards[m].covers) for m in members]
                            distinct_covers_3 = len(all_covers_3) > 0 and any(
                                all_covers_3 - cov for cov in member_covers_3
                            )
                            if not (has_comp_roles_3 or (complementary_3 and distinct_covers_3) or len({cards[m].category for m in members}) > 1):
                                _note(trace, "triple", members, "Keine dokumentierte Verknüpfung und keine erkennbare Ergänzung.")
                                continue
                        max_steps_3 = None

                    combo_3 = self._build(
                        members,
                        pairs_3,
                        plan_3,
                        max_steps_3,
                        checks_3,
                        cards,
                        profile,
                        is_connected=is_connected_3,
                    )
                    if combo_3 is None:
                        _note(trace, "triple", members, "Es konnte keine Kombination aufgebaut werden.")
                        continue

                    seen_triples.add(triple_set)

                    comp_role_cat_rank_3 = 0 if (has_comp_roles_3 or len({cards[m].category for m in members}) > 1) else (0 if complementary_3 else 1)

                    key_3 = (
                        -len(mandatory & all_covers_3),
                        -covered_count_3,
                        0,  # C steuert per Definition einen noch offenen Bedarf bei
                        comp_role_cat_rank_3,
                        _TIME_ORDER[time_status_3],
                        compat_order(combo_3),
                        3,
                        sum(cards[m].rank for m in members),
                        members,
                    )
                    candidates.append((key_3, combo_3))

        candidates.sort(key=lambda kc: kc[0])
        chosen: list[Combination] = []
        seen: set[frozenset[str]] = set()
        decisions: dict[int, str] = {}  # nur Aufzeichnung: Entscheidung je Kandidat (Index in `candidates`)

        max_allowed = min(options.max_combinations, 1 + options.max_alternatives)
        for idx, (_, combo) in enumerate(candidates):
            ms = frozenset(m.abbreviation for m in combo.members)
            if ms in seen:
                decisions[idx] = "duplicate"
                continue

            # Multidimensionale Dominanz- und Redundanzprüfung:
            # Ein Kandidat wird nur dann übersprungen, wenn ein bereits gewählter Kandidat s
            # ihn in allen Dimensionen (Abdeckung, Zeit, Frequenz) dominiert oder eine echte Teilmenge
            # ohne jeden zusätzlichen Nutzen ist.
            is_dominated = False
            for prev in chosen:
                if self._strictly_dominates(prev, combo, cards):
                    is_dominated = True
                    break

            if is_dominated:
                decisions[idx] = "dominated"
                continue

            seen.add(ms)
            chosen.append(combo)
            decisions[idx] = "selected"
            if len(chosen) >= max_allowed:
                break

        if trace is not None:  # Rangliste aller Kandidaten mit Sortierschlüssel und Entscheidung
            trace["candidates"] = [
                {"rank": i + 1, "members": [m.abbreviation for m in combo.members], "kind": combo.kind,
                 "sort_key": list(key), "decision": decisions.get(i, "not_selected_limit_reached")}
                for i, (key, combo) in enumerate(candidates)]

        if chosen:
            primary = chosen[0]
            primary.id = "combo-primary"
            primary.is_primary = True
            primary.title = f"Hauptempfehlung – {primary.kind_label}"

            total_n = len(profile.required_information)
            cov_n = len(primary.covered_needs)
            if primary.kind == "none":
                if total_n > 0 and cov_n == total_n:
                    lead_reason = (
                        f"Als Hauptempfehlung priorisiert: Deckt alle {total_n} dokumentierten Informationsbedarfe "
                        "der Forschungsfrage ab (vergleichende/separate Nutzung; keine dokumentierte Identifier-Verknüpfung)."
                    )
                elif total_n > 0 and cov_n > 0:
                    lead_reason = (
                        f"Als Hauptempfehlung priorisiert: Führt {cov_n} von {total_n} dokumentierten Informationsbedarfen "
                        f"zusammen ({len(primary.uncovered_needs)} Bedarf/Bedarfe offen; vergleichende/separate Nutzung; keine dokumentierte Identifier-Verknüpfung)."
                    )
                else:
                    lead_reason = "Als Hauptempfehlung priorisiert: Führt die zentralen Datensätze der Forschungsfrage zusammen (vergleichende/separate Nutzung; keine dokumentierte Identifier-Verknüpfung)."
            else:
                if total_n > 0 and cov_n == total_n:
                    lead_reason = (
                        f"Als Hauptempfehlung priorisiert: Deckt alle {total_n} dokumentierten Informationsbedarfe "
                        "der Forschungsfrage bei dokumentierter Verknüpfbarkeit ab."
                    )
                elif total_n > 0 and cov_n > 0:
                    lead_reason = (
                        f"Als Hauptempfehlung priorisiert: Führt {cov_n} von {total_n} dokumentierten Informationsbedarfen "
                        f"bei dokumentierter Verknüpfbarkeit zusammen ({len(primary.uncovered_needs)} Bedarf/Bedarfe offen)."
                    )
                elif total_n > 0:
                    lead_reason = (
                        "Als Hauptempfehlung priorisiert: Bietet die höchste Relevanz bei dokumentierter Verknüpfbarkeit "
                        "(spezifische Bedarfsabdeckung anhand der Metadaten nicht gesichert belegbar)."
                    )
                else:
                    lead_reason = "Als Hauptempfehlung priorisiert: Führt die zentralen Datensätze der Forschungsfrage bei dokumentierter Verknüpfbarkeit zusammen."
            primary.reasons.insert(0, lead_reason)

            alternatives = chosen[1:]
            for i, alt in enumerate(alternatives):
                alt.id = f"combo-alt-{i + 1}"
                alt.is_primary = False
                alt.title = f"Alternative {LETTERS[i]} – {alt.kind_label}"
        else:
            primary = None
            alternatives = []

        return primary, alternatives, linked

    def _strictly_dominates(
        self, a: Combination, b: Combination, cards: dict[str, DatasetCard]
    ) -> bool:
        """Prüft multidimensionale Dominanz (P0.2).

        Kandidat a dominiert b, wenn:
        - a alle Bedarfe von b abdeckt (b_covers <= a_covers),
        - a eine echte Teilmenge von b ist und b keine signifikant besseren Zeit-/Frequenzeigenschaften bietet,
        - oder a in allen Metadaten mindestens gleich gut und in der Parzimonie strikt besser ist.
        """
        a_mem = frozenset(m.abbreviation for m in a.members)
        b_mem = frozenset(m.abbreviation for m in b.members)

        if a_mem == b_mem:
            return True

        a_covers = set(a.covered_needs)
        b_covers = set(b.covered_needs)

        # Wenn b Bedarfe abdeckt, die a nicht abdeckt, dominiert a b keinesfalls!
        if not (b_covers <= a_covers):
            return False

        # Prüfe Zeit- und Frequenzeigenschaften
        a_time_status = a.checks[0].status if a.checks else Status.OK
        b_time_status = b.checks[0].status if b.checks else Status.OK
        a_better_or_equal_time = (
            STATUS_SEVERITY[a_time_status] <= STATUS_SEVERITY[b_time_status]
        )

        a_freq_rank = max(
            (FREQ_RANK.get(self.catalog[m].periodicity, 99) for m in a_mem), default=99
        )
        b_freq_rank = max(
            (FREQ_RANK.get(self.catalog[m].periodicity, 99) for m in b_mem), default=99
        )
        a_better_or_equal_freq = a_freq_rank <= b_freq_rank

        # Wenn a eine echte Teilmenge von b ist und b keinen Zeit- oder Frequenzvorteil hat:
        if a_mem < b_mem and a_better_or_equal_time and a_better_or_equal_freq:
            return True

        # Wenn a und b gleiche Abdeckung haben, a kleiner ist und a bei Zeit/Frequenz nicht schlechter ist:
        if (
            a_covers == b_covers
            and len(a_mem) < len(b_mem)
            and a_better_or_equal_time
            and a_better_or_equal_freq
        ):
            # Ausnahme: b ist verbunden, a ist unverbunden -> b bietet Verknüpfungsvorteil, daher keine Dominanz durch a
            return not (a.kind == "none" and b.kind in ("direct", "indirect"))

        return False

    @staticmethod
    def _complementary(members: tuple[str, ...], cards: dict[str, DatasetCard]) -> bool:
        if len(members) == 2:
            a, b = members
            if (
                cards[a].covers == cards[b].covers
                and cards[a].category == cards[b].category
            ):
                return False
        roles_present = {r.role for m in members for r in cards[m].roles}
        if "dependent" in roles_present and "explanatory" in roles_present:
            roles_per_member = [{r.role for r in cards[m].roles} for m in members]
            if any(
                roles_per_member[i] != roles_per_member[j]
                for i in range(len(roles_per_member))
                for j in range(i + 1, len(roles_per_member))
            ):
                return True
        covers = [set(cards[m].covers) for m in members]
        if (
            len(covers) >= 2
            and all(covers)
            and any(
                covers[i] != covers[j]
                for i in range(len(covers))
                for j in range(i + 1, len(covers))
            )
        ):
            return True
        return len({cards[m].category for m in members}) > 1

    def _build(
        self,
        members: tuple[str, ...],
        pairs,
        plan,
        max_steps: int | None,
        checks: list[Check],
        cards: dict[str, DatasetCard],
        profile: RequirementProfile,
        is_connected: bool = True,
    ) -> Combination | None:
        if is_connected:
            kind = "direct" if (max_steps == 0) else "indirect"
            kind_label = (
                "direkte Verknüpfung" if kind == "direct" else "indirekte Verknüpfung"
            )
            if len(members) > 2:
                kind_label += f" ({len(members)} Datensätze)"
            connectivity = (
                "Dokumentierte Verknüpfungsmöglichkeit zwischen beiden Datensätzen erkannt."
                if len(members) == 2
                else f"Alle {len(members)} Datensätze sind über dokumentierte Verknüpfungen verbunden."
            )
        else:
            kind = "none"
            kind_label = f"Keine dokumentierte Verknüpfung ({len(members)} Datensätze)"
            connectivity = (
                "Keine dokumentierte Verknüpfungsmöglichkeit anhand der Metadaten erkannt; "
                "gemeinsame Nutzung z. B. als getrennte Stichproben oder über externe Merkmale denkbar."
                if len(members) == 2
                else f"Für die {len(members)} Datensätze ist keine gemeinsame Verknüpfung dokumentiert."
            )

        mem = [
            Member(
                abbreviation=m,
                name=cards[m].name,
                covers=cards[m].covers,
                roles=cards[m].roles,
                periodicity=cards[m].periodicity,
                category=cards[m].category,
                url=cards[m].url,
            )
            for m in members
        ]

        # Bedarfe des Anforderungsprofils
        all_required_needs = [need.text for need in profile.required_information]
        covered_by_combo = sorted({cov for m in members for cov in cards[m].covers})
        uncovered = [
            need for need in all_required_needs if need not in covered_by_combo
        ]

        if not all_required_needs:
            coverage_status = "Bedarfsabdeckung nicht beurteilbar (keine spezifischen Bedarfe im Profil)"
        elif len(covered_by_combo) == len(all_required_needs):
            coverage_status = f"Vollständige Abdeckung ({len(covered_by_combo)} von {len(all_required_needs)} Informationsbedarfen)"
        elif len(covered_by_combo) > 0:
            coverage_status = f"Teilweise Abdeckung ({len(covered_by_combo)} von {len(all_required_needs)} Informationsbedarfen)"
        else:
            coverage_status = f"Geringe / nicht belegte Abdeckung (0 von {len(all_required_needs)} Informationsbedarfen)"

        reasons: list[str] = []
        if is_connected:
            for p in pairs:
                if p.link.kind == "direct":
                    reasons.append(
                        f"{p.a} und {p.b} teilen den Identifikator {', '.join(p.link.shared_identifiers)}."
                    )
                elif p.link.kind == "indirect":
                    reasons.append(
                        f"{p.a} und {p.b} sind über {p.link.mapping_steps} dokumentierte "
                        f"Mapping-Tabelle(n) verbunden: {p.link.paths[0].description}"
                    )
            if len(members) > 2:
                reasons.append(
                    "Alle Datensätze sind über dokumentierte Verknüpfungen verbunden "
                    "(ggf. über Zwischendatensätze)."
                )
        else:
            reasons.append(
                f"Inhaltlich komplementäre Datensätze ({', '.join(members)}), die unterschiedliche Aspekte der Forschungsfrage abdecken."
            )

        if all_required_needs:
            reasons.append(f"Informationsabdeckung: {coverage_status}.")
        covered = [
            f"{m}: {', '.join(cards[m].covers)}" for m in members if cards[m].covers
        ]
        if covered:
            reasons.append(
                "Beitrag zum Datenbedarf (Textindiz): " + "; ".join(covered) + "."
            )
        cats = sorted({cards[m].category for m in members})
        if len(cats) > 1:
            reasons.append(f"Ergänzende Perspektiven: {', '.join(cats)}.")
        reasons.append(checks[0].detail)

        limitations: list[str] = []
        if not is_connected:
            limitations.append(
                "Keine dokumentierte Verknüpfungsmöglichkeit anhand der Metadaten erkannt: Eine Zusammenführung auf Beobachtungsebene ist im Katalog nicht belegt."
            )
        if uncovered:
            limitations.append(
                f"Offene Informationsbedarfe (nicht durch diese Kombination belegt): {', '.join(uncovered)}."
            )
        for p in pairs:
            if p.link.kind != "none":
                limitations += [
                    n
                    for n in p.link.notes
                    if "Qualität" in n
                    or "Kettenlänge" in n
                    or "Form" in n
                    or "Informationsverlust" in n
                ]
            for c in p.checks:
                if c.key in ("periodicity", "unit") and c.status in (
                    Status.LIMITED,
                    Status.CONFLICT,
                    Status.UNKNOWN,
                ):
                    limitations.append(f"{c.label}: {c.detail}")
        if checks[0].status in (Status.LIMITED, Status.UNKNOWN, Status.CONFLICT):
            limitations.append(f"{checks[0].label}: {checks[0].detail}")
        if max_steps and max_steps >= 2:
            limitations.append(
                f"Der Pfad benötigt {max_steps} Mapping-Schritte; jeder Zwischenschritt kann "
                "Beobachtungen und Genauigkeit kosten (nicht quantifizierbar)."
            )
        limitations = list(dict.fromkeys(limitations))

        unknowns = [
            EMPIRICAL_UNKNOWN,
            "Geografische Kompatibilität: im Katalog nicht dokumentiert.",
        ]
        for m in members:
            d = self.catalog[m]
            if d.time.end_year is None:
                unknowns.append(
                    f"{m}: Ende des Zeitraums im Katalog nicht dokumentiert."
                )
            if not d.identifiers:
                unknowns.append(f"{m}: keine Identifikatoren im Katalog dokumentiert.")
        all_checks = (
            checks + [c for p in pairs for c in p.checks if c.key == "empirical"][:1]
        )

        time_chk = checks[0]
        p_checks = [c for p in pairs for c in p.checks if c.key == "periodicity"]
        p_status = p_checks[0].status if p_checks else Status.OK
        p_detail = (
            p_checks[0].detail
            if p_checks
            else "Periodizität beider Datensätze kompatibel."
        )
        u_checks = [c for p in pairs for c in p.checks if c.key == "unit"]
        u_status = u_checks[0].status if u_checks else Status.OK
        u_detail = (
            u_checks[0].detail if u_checks else "Beobachtungseinheiten kompatibel."
        )

        suitability = SuitabilitySummary(
            covered_needs=covered_by_combo,
            uncovered_needs=uncovered,
            coverage_status=coverage_status,
            time_status=time_chk.status,
            time_label=time_chk.label,
            time_detail=time_chk.detail,
            periodicity_status=p_status,
            periodicity_detail=p_detail,
            unit_status=u_status,
            unit_detail=u_detail,
            unit_is_heuristic=True,
        )
        shared_ids = sorted(
            {ident for p in pairs for ident in p.link.shared_identifiers}
        )
        compatibility = CompatibilitySummary(
            link_kind=kind,
            link_label=kind_label,
            mapping_steps=max_steps if is_connected else None,
            shared_identifiers=shared_ids,
            join_plan=plan if is_connected else [],
            empirical_evidence=EmpiricalEvidence.NOT_TESTED,
            empirical_detail=EMPIRICAL_UNKNOWN,
        )

        return Combination(
            id="",
            title="",
            recommendation_type="combination",
            kind=kind,
            kind_label=kind_label,
            members=mem,
            connectivity=connectivity,
            join_plan=plan,
            max_mapping_steps=max_steps,
            pairs=pairs,
            checks=all_checks,
            reasons=reasons,
            limitations=limitations,
            unknowns=unknowns,
            graph=self.engine.graph_view(list(members), pairs, plan)
            if is_connected
            else self.engine.graph_view(list(members), [], []),
            covered_needs=covered_by_combo,
            uncovered_needs=uncovered,
            coverage_status=coverage_status,
            suitability=suitability,
            compatibility=compatibility,
        )

    # ------------------------------------------------------------------ Weitere Datensätze
    def _further(self, card: DatasetCard, has_link: bool) -> FurtherDataset:
        if has_link:
            reason = (
                "Thematisch passend; dokumentierte Verknüpfungen bestehen, der Datensatz erscheint aber in "
                "keiner der angezeigten Kombinationen (z. B. wegen Auswahlgrenze oder zeitlicher Einschränkung)."
            )
        else:
            reason = (
                "Thematisch passend, aber unter den gefundenen Datensätzen wurde keine dokumentierte "
                "Verknüpfung erkannt. Er ist deshalb nicht ausgeschlossen: eine Verknüpfung kann außerhalb "
                "der Metadaten möglich sein."
            )
        if card.keyword_rank is None and card.semantic_rank is not None:
            reason = (
                "Inhaltlich nah an der Fragestellung (semantische Suche). " + reason
            )
        return FurtherDataset(
            abbreviation=card.abbreviation, name=card.name, reason=reason
        )
