# Pipeline-Schritt 3: Datensatzkombinationen, Eignungs- & Kompatibilitätsprüfung und Empfehlungslogik

Dieses Dokument beschreibt die methodischen Grundlagen und die technische Implementierung des **dritten Schritts** der *Data-Matchmaking*-Pipeline: Die Generierung, multidimensionale Eignungs- und Kompatibilitätsprüfung, Dominanzfilterung und das parzimonische Ranking von Datensatzkombinationen und Einzeldatensätzen.

---

## 1. Übersicht und mathematisches Graphmodell

Die Kompatibilitätsengine ([`backend/services/compatibility_engine.py`](backend/services/compatibility_engine.py:1)) pflegt ein ungerichtetes Graphmodell (nicht bipartit: Identifikatoren sind untereinander über Mapping-Kanten verbunden) in **NetworkX**:

### 1.1 Graph-Topologie
- **Knoten**:
  - `ds:<Kürzel>`: Datensatzknoten (z. B. `ds:MiDi`, `ds:JANIS-Ustan`).
  - `id:<Name>`: Identifikatorknoten (z. B. `id:SYSNR`, `id:ISIN`, `id:BVD_CD`).
- **Kanten**:
  - `ds` $\leftrightarrow$ `id` (Attribut `kind="uses"`): Datensatz nutzt diesen Identifikator.
  - `id` $\leftrightarrow$ `id` (Attribut `kind="mapping"`): Dokumentierte Mapping-Tabelle in `data/mapping.json` (wird ungerichtet in beide Richtungen angelegt).

```
[ Datensatz A ] --(uses)--> [ ID_1 ] --(mapping)--> [ ID_2 ] <-- (uses)-- [ Datensatz B ]
```

### 1.2 Verknüpfungstypen (`LinkInfo`)
1. **Direkt verknüpfbar (`kind="direct"`, `mapping_steps=0`)**:
   - Die Datensätze teilen mindestens einen gemeinsamen Identifikator ($I_A \cap I_B \neq \emptyset$).
2. **Indirekt verknüpfbar (`kind="indirect"`, `mapping_steps >= 1`)**:
   - Kürzester Pfad im Identifikator-Mapping-Graph (`all_shortest_paths`). Die Distanz entspricht der Anzahl der Mapping-Tabellen-Schritte.
3. **Keine Verknüpfung dokumentiert (`kind="none"`, `mapping_steps=None`)**:
   - Kein dokumentierter Pfad zwischen den Identifikatoren oder mindestens ein Datensatz besitzt keine dokumentierten Identifikatoren. *Wortlautkonvention: „keine dokumentierte Verknüpfungsmöglichkeit anhand der Metadaten erkannt“, niemals „nicht kombinierbar“.*

### 1.3 Minimaler Spannbaum für Mengen $\ge 2$ (`join_plan`)
Für jede Teilmenge von Datensätzen wird ein gewichteter Graph aufgebaut, dessen Kantengewichte den Mapping-Schritten entsprechen. Der minimale Spannbaum (`nx.minimum_spanning_tree`) liefert den sparsamsten Verknüpfungsplan sowie die Anzahl der Zusammenhangskomponenten (`comps`).

---

## 2. Schrittweise Kandidatengenerierung (Zweistufiger Prozess)

Die Kandidatenbildung ([`backend/services/recommendation.py`](backend/services/recommendation.py:152)) erfolgt in einem strukturierten, zweistufigen Prozess aus den Top-$N$ Einzelkandidaten:

```
              Schritt 0: Einzeldatensätze (falls min_set_size <= 1)
                                      |
              Schritt 1: Zweierkombinationen als Ausgangspunkt
                         (Eignung, inhaltlicher Beitrag, Verknüpfbarkeit)
                                      |
              Schritt 2: Nachgelagerte Prüfung für Dreierkombinationen
                         (Nur bei ungedecktem Informationsbedarf)
                                      |
                                      v
                      [ Multidimensionale Dominanzprüfung ]
                                      |
                                      v
                      [ Lexikografisches Ranking nach Key ]
                                      |
                                      v
                      [ Primary + Alternativen (1..N) ]
```

### 2.1 Ablauf der Stufen

1. **Stufe 0: Einzeldatensätze (für $1 \le \text{max\_set\_size}$ und $\text{min\_set\_size} \le 1$)**:
   - Prüfung auf Eignung als Einzeldatensatz und Zeitkompatibilität.
2. **Stufe 1: Zweierkombinationen als Ausgangspunkt ($\text{max\_set\_size} \ge 2$)**:
   - Bildung aller plausiblen Paare $(A, B)$ aus den Top-Kandidaten (Zwillingsausschluss).
   - Prüfung der technischen Verknüpfbarkeit (direkt, indirekt 1-Schritt, indirekt Mehrschritt, keine Verknüpfung).
   - Prüfung des inhaltlichen Beitrags: Beide Datensätze müssen einen nachvollziehbaren Beitrag zur Forschungsfrage leisten.
   - Unverbundene Paare werden nur bei nachgewiesener inhaltlicher Komplementarität zugelassen.
3. **Stufe 2: Nachgelagerte Prüfung auf Dreierkombinationen ($\text{max\_set\_size} \ge 3$)**:
   - Für jede geeignete Zweierkombination wird geprüft, welche Bedarfe noch offen sind (`uncovered_needs`).
   - Deckt das Paar bereits alle Bedarfe vollständig ab, wird **kein** dritter Datensatz ergänzt (Parzimonie).
   - Bei offenen Bedarfen wird unter den verbleibenden Kandidaten gezielt nach einem Datensatz $C$ gesucht, der mindestens einen der offenen Bedarfe deckt und sich sinnvoll in die Kombination integrieren lässt.
   - Die resultierende Dreierkombination $(A, B, C)$ wird als Ganzes bewertet (Spannbaum, Kettenlänge, Zeit- und Frequenzeigenschaften).

### 2.2 Zwillingsausschluss (`_twins`)
Paare von Zwillingsdatensätzen (z. B. `BISTA-DOM` und `BISTA-MOF`), die denselben Grunddatenbestand aus verschiedenen statistischen Perspektiven abbilden, werden nicht als Kombination vorgeschlagen.

### 2.3 Differenzierte Zeitprüfung: Verknüpfung vs. Getrennte Nutzung
- **Verbundene Kombination (`linked=True`, `is_connected=True`)**:
  - Erfordert eine zeitliche Schnittmenge $[\max(\text{start}), \min(\text{end})]$.
  - Ist das Schnittintervall leer, liegt ein echter Zeitkonflikt vor $\to$ `Status.CONFLICT` (Kandidat wird verworfen, siehe Priorität unten).
- **Unverbundene Kombination (`linked=False`, `is_connected=False`)**:
  - Dient der vergleichenden oder separaten Stichprobenanalyse (z. B. historischer vs. moderner Strukturvergleich).
  - Fehlende Überdeckung führt **nicht** zum K.-o., sondern zu `Status.LIMITED` (bzw. `Status.UNKNOWN` bei nicht vorgegebenem Zeitraum) mit dem Hinweis: *„Datensätze decken getrennte Zeiträume für separate/vergleichende Nutzung ab.“*

**Priorität des Zeitraums (`_time_knockout`)**: Ein `Status.CONFLICT` verwirft den Kandidaten nur, wenn (a) `time_period.priority == mandatory` gilt oder (b) sich die Datensätze **untereinander** zeitlich widersprechen (verbundene Menge ohne gemeinsame Jahre; dann ist die Verknüpfung nicht möglich, unabhängig von der Priorität; geprüft ohne gesuchten Zeitraum). Verfehlt nur ein **nicht zwingender** Zeitraum (`preferred`/`optional`), bleibt der Kandidat sichtbar, `checks[0].status` bleibt `CONFLICT` und `_TIME_ORDER` sortiert ihn nach hinten. Die Statusbedeutungen ändern sich nicht.

---

## 3. Komplementaritätslogik für unverbundene Kombinationen

Unverbundene Kombinationen (`kind="none"`) werden im Rahmen der Kandidatengenerierung zugelassen, wenn die beteiligten Datensätze inhaltlich komplementär sind ([`backend/services/recommendation.py:236`](backend/services/recommendation.py:236)):

$$\text{Zulassung} \iff \text{has\_comp\_roles} \lor (\text{complementary} \land \text{distinct\_covers})$$

### 3.1 Leitprinzip der Komplementaritätsprüfung
**Die Komplementaritätsprüfung verlangt keinen exklusiven Informationsbeitrag jedes einzelnen Datensatzes. Eine teilweise Überschneidung oder eine Teilmengenbeziehung zwischen den Bedarfsabdeckungen ist für sich genommen kein Ausschlussgrund.**

Insbesondere gilt:
- Ein Datensatzpaar wird **nicht** verworfen, bloß weil Datensatz $B$ nur eine Teilmenge der Bedarfe von Datensatz $A$ abdeckt.
- Ein Datensatz muss keinen zwingend exklusiven Informationsbedarf nachweisen, um als unverbundener Partner zugelassen zu werden.
- Unterscheiden sich die `covers`-Mengen der beteiligten Datensätze (`distinct_covers`) oder liegen komplementäre Kategorien/Rollen vor, wird die Kombination als gültiger Kandidat gebildet.

### 3.2 Methodische Konsequenz
Die Zulassung einer unverbundenen Kombination bedeutet **nicht automatisch**, dass sie gegenüber einer Einzeldatensatz-Empfehlung überlegen ist. 
Die tatsächliche Bewertung, Priorisierung und Redundanzbereinigung erfolgt im nachgelagerten Schritt über die **multidimensionale Dominanzprüfung** und die **lexikografische Rangfolge**:
- Deckt Einzeldatensatz $A$ alle Bedarfe vollständig ab und bietet Datensatz $B$ keinen zusätzlichen Zeit- oder Frequenzvorteil, wird die Kombination $\{A, B\}$ durch den Dominanzfilter zugunsten der sparsameren Einzelempfehlung (Occam's Razor) unterdrückt.
- Bietet Datensatz $B$ jedoch einen echten Mehrwert (z. B. eine längere historische Zeitreihe für einen Teilbedarf), bleibt die Kombination $\{A, B\}$ als wissenschaftlich relevante Alternative erhalten.

---

## 4. Multidimensionale Dominanz- und Redundanzprüfung (`_strictly_dominates`)

Um Forschenden weder redundante Obermengen aufzudrängen noch wertvolle methodische Optionen zu unterschlagen, führt das System eine multidimensionale Pareto-Dominanzprüfung durch ([`backend/services/recommendation.py:378`](backend/services/recommendation.py:378)):

Kandidat $A$ dominiert Kandidat $B$ ($A \succ B$) genau dann, wenn:
1. $A$ alle Bedarfe von $B$ abdeckt ($\text{covers}(B) \subseteq \text{covers}(A)$),
2. $A$ im Zeitstatus und abgedeckten Intervall mindestens gleichwertig ist ($\text{time}(A) \le \text{time}(B)$),
3. $A$ in Frequenz/Granularität mindestens gleichwertig ist ($\text{freq}(A) \le \text{freq}(B)$),
4. und $A$ entweder eine echte Teilmenge von $B$ ist ($A \subset B$) oder $A$ bei gleicher Abdeckung parzimonischer ist ($|A| < |B|$).

**Wissenschaftlicher Mehrwert**: Bietet Kandidat $B$ einen längeren Untersuchungszeitraum oder eine feinere Periodizität (z. B. monatlich statt jährlich), wird $B$ **nicht unterdrückt**, sondern als methodische **Alternative** erhalten.

---

## 5. Konsequente Trennung von Eignung und Kompatibilität

Das Datenmodell trennt inhaltliche Eignung und relationale Kompatibilität strikt in zwei eigenständige Strukturen ([`backend/models/results.py:108`](backend/models/results.py:108)):

### 5.1 `SuitabilitySummary` (Inhaltliche Passung)
- `covered_needs`: Liste der belegten Informationsbedarfe.
- `uncovered_needs`: Explizit ausgewiesene offene Bedarfe.
- `coverage_status`: Vollständige, teilweise oder nicht belegte Abdeckung.
- `time_status`, `periodicity_status`, `unit_status`.
- `unit_is_heuristic = True`: Transparenter Hinweis, dass Beobachtungseinheiten mangels eigenem Katalogfeld heuristisch abgeleitet sind.

### 5.2 `CompatibilitySummary` (Relationale Verknüpfbarkeit)
- `link_kind`: `"single"`, `"direct"`, `"indirect"`, `"none"`, `"unknown"`.
- `link_label`: Ausführliche Statusbeschreibung aus `LABEL_*`.
- `mapping_steps`: Anzahl der Mapping-Tabellen-Schritte.
- `shared_identifiers`: Schnittmenge gemeinsamer Identifikatoren.
- `join_plan`: Sequenz konkreter Join-Schritte.
- `empirical_evidence`: `EmpiricalEvidence.NOT_TESTED` (Metadaten-Dokumentation $\neq$ geprüfter empirischer Join-Erfolg).

---

## 6. Lexikografisches Ranking & Priorisierungsordnung

Jeder zulässige Kandidat erhält einen Sortierschlüssel (7 Stufen plus die vorangestellte Abdeckung zwingender Bedarfe, Stufe 0). Kleinere Werte gewinnen. Stufe 0 ist eine lexikografische Rangfolge, keine Gewichtung und kein Score; sie ist ohne zwingende Bedarfe wirkungslos:

```python
key = (
    -len(mandatory & covers),    # 0. Abdeckung zwingender Informationsbedarfe (ohne zwingende Bedarfe stets 0)
    -covered_count,              # 1. Höchste Zahl abgedeckter Informationsbedarfe
    comp_flag,                   # 2. Rollen- und Perspektivenkomplementarität (0 = ja, 1 = nein)
    _TIME_ORDER[time_status],    # 3. Zeitstatus: OK (0) < LIMITED (1) < UNKNOWN (2)
    compat_order,                # 4. Kompatibilitätsordnung:
                                 #    - Single: (0, 0)
                                 #    - Direct: (1, 0)
                                 #    - Indirect: (2, mapping_steps)
                                 #    - Unlinked: (3, 0)
    len(members),                # 5. Parzimonie: Weniger Datensätze gewinnen bei gleicher Eignung
    sum(cards[m].rank for m in members), # 6. Summe der RRF-Suchränge (Tie-Breaker)
    members                      # 7. Lexikografischer Tie-Breaker
)
```

### Strukturierung der Ausgabe (`RecommendationResponse`):
- `primary_recommendation`: Der Bestplatzierte nach obigem Sortierschlüssel.
- `alternatives`: Die nachfolgenden $K$ distinkten Kandidaten (gedeckelt durch `max_alternatives`).
- `combinations`: Die Verkettung aus Primary und Alternativen (zur Abwärtskompatibilität und für UI-Zähler).

---

## 7. Zentrale Regelmatrix

| ID | Regel | Bedingung | Ausgelöste Aktion | Betroffene Stelle | Fachliche Auswirkung |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **R01** | **Single Admission** | `size == 1 and time_status != Status.CONFLICT` | Erzeugt Single-Objekt mit `recommendation_type="single"` | `recommendation.py:178` | Einzeldatensätze nehmen parzimonisch am Ranking teil. |
| **R02** | **Twin Exclusion** | `pair in self._twins` | Überspringen (`continue`) | `recommendation.py:204` | Verhindert Kombination ununterscheidbarer Teilbestände. |
| **R03** | **Linked Time Check** | `is_connected=True and intersection == empty` | `time_status = Status.CONFLICT` $\to$ Verwerfen | `metadata_checks.py:83` | Schließt unvereinbare relationale Joins aus. |
| **R04** | **Unlinked Time Check**| `is_connected=False and intersection == empty` | `time_status = Status.LIMITED / UNKNOWN` | `metadata_checks.py:64` | Erhält vergleichende Datensätze über getrennte Zeiträume. |
| **R05** | **Complementary Admission** | `has_comp_roles or (complementary and distinct_covers)` | Zulassung als `kind="none"` Kandidat | `recommendation.py:243` | Lässt unverbundene Paare/Tripel bei unterscheidbaren Bedarfen oder Perspektiven zu (kein Zwang zu exklusiven Beiträgen). |
| **R06** | **Unconnected Rejection** | Identische Bedarfe und identische Kategorie ohne Rollen | Verwerfen (`continue`) | `recommendation.py:244` | Verhindert Schein-Kombinationen vollständig deckungsgleicher Datensätze. |
| **R07** | **Multidimensional Dominance** | `a` dominiert `b` in Abdeckung, Zeit und Frequenz | `b` wird unterdrückt | `recommendation.py:378` | Saubere Filterung echter Redundanzen zugunsten sparsamerer Lösungen. |
| **R08** | **Alternative Retention** | `b` bietet abweichenden Zeitraum/Frequenz | `b` bleibt als Alternative | `recommendation.py:397` | Erhält wertvolle methodische Optionen (z. B. längere Zeitreihen). |
| **R09** | **Lexicographic Ranking** | Sortierung nach 7-Stufen-Schlüssel | Bestimmt `primary` und `alternatives` | `recommendation.py:260` | Deterministische, nachvollziehbare Reihenfolge. |
| **R10** | **Evidence Demarcation** | Keine empirischen Joindaten | `empirical_evidence = NOT_TESTED` | `recommendation.py:759` | Transparenz über Grenzen der Metadaten. |

---

## 8. Validierte Ground-Truth- und Grenzszenarien

Das Verhalten der Empfehlungslogik ist durch **172 automatisierte Tests** (darunter 8 Ground-Truth-Fälle in `tests/test_iteration3_intelligent_recommendation.py` und 12 Grenzszenarien in `tests/test_iteration4_advanced_recommendation.py`) abgesichert:

| Szenario / Ground Truth | Konstellation | Erwartetes & verifiziertes Ergebnis |
| :--- | :--- | :--- |
| **GT_001 (MiDi + JANIS-Ustan)** | FDI (`explanatory`) + Firm Performance (`dependent`) | Indirekte Kombination über BVD-Mapping (`kind="indirect"`). |
| **GT_002 (AUSTA + BISTA-DOM)** | Devisenrisiko + Bankbilanz | Direkte Verknüpfung über gemeinsamen Schlüssel `BAID` (`kind="direct"`). |
| **GT_003 (AUSTA Single)** | Sanktionen & Auslandspositionen | Parzimonische Einzelempfehlung (`recommendation_type="single"`). |
| **GT_011 / GT_012 (BOP-HH + BOP-F)** | Haushalts- & Unternehmensinflationserwartungen | Unverbundene Komplementärempfehlung (`kind="none"`). |
| **Szenario 7 (Zeitdisjunktheit)** | Historischer Vergleich über getrennte Zeiträume (`linked=False`) | Wird als `Status.LIMITED` erhalten (kein K.-o. bei unverbundener Nutzung). |
| **Szenario 11 (Teilmengen-Abdeckung)** | $A$ deckt $N_1, N_2$ (2010–2020) ab, $B$ deckt nur $N_1$ (2000–2020) ab | Unverbundene Kombination $\{A, B\}$ wird zugelassen und bleibt wegen Zeitvorteil von $B$ als Alternative erhalten. |
| **Szenario 12 (Teilmengen-Parzimonie)** | $A$ deckt $N_1, N_2$ (2000–2020) ab, $B$ deckt nur $N_1$ (2000–2020) ab | Single $A$ wird Primary; $\{A, B\}$ wird im Dominanzfilter sauber unterdrückt. |
