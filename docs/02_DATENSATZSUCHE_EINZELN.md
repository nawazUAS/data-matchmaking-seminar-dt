# Pipeline-Schritt 2: Suche, Filterung und Bewertung von Einzeldatensätzen

Dieses Dokument beschreibt die Verfahren zur Suche, Vorfilterung, Relevanzbewertung und Einzelempfehlung von Datensätzen im **zweiten Schritt** der *Data-Matchmaking*-Pipeline.

---

## 1. Übersicht und Datenfluss

Die Datensatzsuche ([`backend/services/dataset_search.py`](backend/services/dataset_search.py:1)) ermittelt aus dem Anforderungsprofil eine geordnete Liste relevanter Einzeldatensätze aus dem Bundesbank-Forschungsdatenkatalog (34 Datensätze).

```
   +-----------------------------------------------------------+
   |                  RequirementProfile                       |
   | (Suchbegriffe, Informationsbedarfe, Rollen, Zeit, Filter) |
   +-----------------------------------------------------------+
                                |
                                v
   +-----------------------------------------------------------+
   |            1. Strukturierte Vorfilterung                  |
   | (Kategorien, Frequenzen, Identifikatoren, Zeitfenster)    |
   | -> Ausgeschlossene Datensätze in `excluded` mit Grund     |
   +-----------------------------------------------------------+
                                |
                                v
             +------------------+------------------+
             |                                     |
             v                                     v
   +-------------------+                 +-------------------+
   |   2a. BM25-Suche  |                 | 2b. Embedding     |
   | (Exakte Terme,    |                 | (Semantische      |
   |  Katalogfelder,   |                 |  Vektornähe,      |
   |  IDF/TF-Scoring)  |                 |  Cosine-Sim)      |
   +-------------------+                 +-------------------+
             |                                     |
             +------------------+------------------+
                                |
                                v
   +-----------------------------------------------------------+
   |            3. Reciprocal Rank Fusion (RRF, k=60)          |
   |     Fusion der Ränge zur rein relativen Sortierung        |
   +-----------------------------------------------------------+
                                |
                                v
   +-----------------------------------------------------------+
   |            4. Bedarfs- und Rollen-Matching                |
   | (Prüfung, welche Informationsbedarfe ein Datensatz deckt) |
   +-----------------------------------------------------------+
                                |
                                v
   +-----------------------------------------------------------+
   |            5. Deterministische Metadatenprüfungen         |
   | (Zeit, Periodizität, Einheit, Geografie, IDs, Variablen)  |
   +-----------------------------------------------------------+
                                |
                                v
   +-----------------------------------------------------------+
   |                     DatasetCard                           |
   | (Relevanzbegründung, Abdeckung, Rollenhinweise, Checks)   |
   +-----------------------------------------------------------+
```

---

## 2. Suchbegriff-Generierung (`build_keyword_terms`)

Zur Formulierung der Suchanfrage werden deutsche und englische Terme aus mehreren Profilquellen zusammengeführt und normalisiert. Die Priorität der Anforderungen (`mandatory` | `preferred` | `optional`, Schritt 1) bestimmt dabei Reihenfolge und Umfang, **nicht** die BM25-Gewichtung (jeder Begriff zählt einmal, die Liste ist dedupliziert):
1. **Kern (`mandatory`)**: `need.text` und `need.search_terms` zwingender Informationsbedarfe sowie zwingende Forschungsgegenstände. Sie stehen zuerst und werden nie gekürzt.
2. **Erweiterung (`preferred`)**: `profile.search_terms`, `profile.synonyms`, gewünschte Informationsbedarfe und Forschungsgegenstände. Ohne Prioritätsunterschiede (alles `preferred`: Regelanalyse, manuelle Profile) entsteht genau die bisherige Liste.
3. **Konzeptlexikon-Expansion**: Automatische Übersetzung deutscher ökonomischer Begriffe in englische Katalog-Deskriptoren über [`concept_terms`](backend/services/research_analyzer.py) auf Frage, Kern und Erweiterung (nicht auf optionale Angaben).
4. **Katalogkürzel-Erkennung**: Wird ein offizielles Kürzel (z. B. `MiDi`, `AUSTA`, `BISTA-DOM`) im Fragetext erwähnt, wird es exakt in die Termliste aufgenommen.
5. **Beobachtungseinheiten**: Rückübersetzung gewünschter Einheiten (z. B. `Unternehmen` $\to$ `Enterprises`).
6. **Optionale Hinweise (`optional`)**: Begriffe optionaler Bedarfe/Gegenstände (samt Lexikon-Expansion) kommen zuletzt, nur soweit sie nicht schon enthalten sind, und höchstens `MAX_OPTIONAL_TERMS = 4`. Das ist eine pragmatische Begrenzung ohne fachliche Gewichtung. Gibt es sonst keine Begriffe, entfällt die Deckelung, damit die Anfrage nicht leer bleibt.

Auch die übrigen Begrenzungen folgen der Priorität: `_need_queries` sortiert zwingende Bedarfe vor gewünschte vor optionale (stabil), sodass `MAX_NEED_QUERIES = 6` nie einen zwingenden Bedarf wegen optionaler verdrängt; `_semantic_text` stellt optionale Angaben ans Ende der (auf 1500 Zeichen begrenzten) Embedding-Anfrage.

### Normalisierung (`_tokens`):
- Filterung von Zahlen (Jahreszahlen sind Filter, keine Textsuchbegriffe).
- Entfernung von Stopp- und Füllwörtern (`STOPWORDS_DE_EN`, `EXTRA_STOPWORDS`).

---

## 3. Suchverfahren und Fusionslogik

Das Suchverfahren ist `SearchMethod` (`bm25`, `embedding`, `hybrid`). Welche Sicht aktiv ist, bestimmt `DEVELOPER_MODE` (Backend):

| Sicht | Wirksames Verfahren | Fallback |
|---|---|---|
| Nutzersicht (Standard) | immer `hybrid` (BM25 + Embeddings); `options.search_method` des Clients wird ignoriert (`_options` in `backend/api/routes.py`) | ohne Key, ohne Embeddings oder bei API-Fehler automatisch nur BM25 (`keywords_only`) mit Hinweis in `notices` |
| Entwicklersicht (`DEVELOPER_MODE=true`) | frei wählbar: `bm25`, `embedding`, `hybrid` | nur `hybrid` fällt auf BM25 zurück; `embedding` wechselt nie still (leere Treffer mit Hinweis) |

Beide Sichten laufen durch dieselbe Methode `DatasetSearch.search`:

### 3.1 BM25 (`backend/core/search.py`)
- Eigene, schlanke Implementierung des Okapi-BM25-Algorithmus ($k_1=1.5, b=0.75$).
- **Suchraum pro Datensatz**: Name, Kategorie, Kurzbeschreibung und Beschreibungen aller Teilbestände (`parts`).
- **Sicherheitskonform**: Keine externe, ungepflegte Abhängigkeit (gemäß Sicherheitsregelwerk).

### 3.2 Semantische Suche (`EmbeddingIndex`)
- Erzeugt Vektoreinbettungen via `text-embedding-3-small`.
- Berechnet Cosine Similarity zwischen der aggregierten Profilanfrage und den vorab gecachten Datensatz-Einbettungen.
- **Caching**: Persistente Speicherung der Datensatz-Vektoren als JSON (`.cache/dataset_embeddings.json`, Schlüssel = SHA-256 aus Modellname und Text).
- **Ausfallsicherheit**: Schlägt die API fehl oder fehlt der Key, wechselt das System bei explizit gewählter Vektorsuche (nur in der Entwicklersicht möglich) nie still auf BM25, sondern liefert leere Treffer mit transparentem Hinweis. In `hybrid` (Standard, Nutzersicht) fällt es ausgewiesen auf BM25 zurück. Bei Fehlern tritt ein 60-Sekunden-Backoff in Kraft.

### 3.3 Reciprocal Rank Fusion (RRF)
Im Standardmodus (`hybrid`) werden die Ränge beider Verfahren fusioniert:

$$\text{RRF-Score}(d) = \sum_{m \in \{\text{BM25}, \text{Embedding}\}} \frac{1}{k + r_m(d)} \quad \text{mit } k = 60$$

**Wichtige Eigenschaft**: Der RRF-Wert dient ausschließlich der internen Sortierung. Er wird im UI **nie als Prozentwert oder Gesamtscore angezeigt**, um keinen falschen Eindruck eines quantitativ geprüften Qualitätsurteils zu erwecken.

---

## 4. Strukturierte Vorfilterung & K.-o.-Kriterien

Vor der Textsuche filtert `_filter` die Datensätze deterministisch. Harte Ausschlüsse gibt es nur aufgrund ausdrücklicher Nutzerfilter oder eines **zwingenden** Zeitraums; nicht erfüllte `preferred`-/`optional`-Anforderungen schließen nie aus, und fehlende Katalogangaben bleiben `UNKNOWN` (nie Konflikt oder Nichterfüllung):
- **Kategorien & Periodizitäten**: Abgleich mit Auswahllisten.
- **Identifikatoren**: Erfordert das Vorhandensein bestimmter Identifier im Katalog.
- **Zeitfilter (K.-o.-Kriterium, nur bei `time_period.priority == mandatory`)**:
  - Liegt ein zwingender Zeitraum vollständig außerhalb der dokumentierten Datensatzlaufzeit, wird der Datensatz hart ausgeschlossen (`apply_time_filter=True`, Standard).
  - Ist der Zeitraum nur `preferred`/`optional` (auch die Vorgabe bei manuellen Profilen und der Regelanalyse), wird nicht ausgeschlossen: Der Datensatz bleibt mit Zeitstatus `CONFLICT` sichtbar, die Karte vermerkt in `why`, dass der Zeitraum nicht zwingend ist. Die Priorität ändert den Status nicht, nur die Folge. Dieselbe Regel gilt für die Kandidatenbildung (siehe Schritt 3, `_time_knockout`).
  - **Behandlung fehlender Endjahre**: Bei 15 von 34 Datensätzen fehlt im Katalog das `end_year`. Dies bedeutet formal „Ende nicht dokumentiert“ (`TimeSpan.end_status`), **nicht** „laufend“. Nur wenn der Nutzer die Option `assume_open_end_ongoing=True` wählt, wird das fehlende Endjahr als bis heute reichend interpretiert.

---

## 5. Relevanzkarten (`DatasetCard`) & Einzelbewertung

Für jeden Treffer wird eine Relevanzkarte erstellt:

### 5.1 Bedarfsabdeckung (`_coverage`)
Das System prüft je Informationsbedarf (`InformationNeed`), ob ein Datensatz als Quelle infrage kommt:
- **BM25-Bedarfssuche**: Ein Datensatz deckt einen Bedarf ab, wenn sein BM25-Score mindestens $50\,\%$ des Maximalscores für diesen Bedarf erreicht (`COVER_BM25_REL = 0.5`).
- **Semantische Bedarfssuche**: Ergänzung durch die Top-3 semantischen Treffer für diesen spezifischen Bedarf (`COVER_SEMANTIC_TOP = 3`).
- **Begrenzung**: Es werden höchstens 6 Informationsbedarfe einzeln abgefragt (`MAX_NEED_QUERIES = 6`), zwingende zuerst.
- **Priorität in der Darstellung**: `DatasetCard.covers_priorities` ordnet jedem thematisch adressierten Bedarf seine Priorität zu. Unterscheiden sich die Prioritäten im Profil, gruppiert `why` die Abdeckung („… ab (zwingend: A, gewünscht: B, optional: C).“); sonst bleibt der bisherige Wortlaut. In Schritt 3 steht die Abdeckung zwingender Bedarfe lexikografisch vor der Gesamtzahl (Stufe 0 des Sortierschlüssels, kein Score).
- **Relevanz ≠ Variablenabdeckung**: Die Abdeckung ist ein Textindiz (BM25/Embedding) und nie Beleg für eine konkrete Variable. Die Priorität ändert diese Bewertung nicht; `variables` bleibt `UNKNOWN`.

### 5.2 Rollenzuordnung (`_roles`)
Wurde im Anforderungsprofil eine methodische Rolle für einen Bedarf definiert (`dependent`, `explanatory`, `control`, `context`), wird diese Rolle an den Datensatz propagiert (`RoleHint`).

### 5.3 Deterministische Metadatenprüfungen (`metadata_checks.py`)
Jeder Datensatz wird nach 6 Dimensionen geprüft und erhält einen Ampelstatus (`OK`, `LIMITED`, `UNKNOWN`, `CONFLICT`):
1. **`time`**: Zeitliche Überdeckung.
2. **`frequency`**: Übereinstimmung der Frequenz (z. B. Quartalsdaten vs. Jahresdaten $\to$ `LIMITED`).
3. **`unit`**: Passung der Beobachtungseinheit (heuristisch aus Kategorie abgeleitet, als solche gekennzeichnet).
4. **`geography`**: Status immer `UNKNOWN`, da räumliche Abdeckung im Katalog nicht strukturiert vorliegt.
5. **`identifier`**: Verfügbarkeit dokumentierter Identifikatoren (`SYSNR`, `ISIN`, `PATSTAT_CD` etc.).
6. **`variables`**: Variablenverzeichnis (im Katalog nicht vorhanden $\to$ Hinweis).

Die Prüfungen beschreiben Fakten der Metadaten; ihre Statusbedeutungen (`UNKNOWN` = Katalog schweigt, `LIMITED`, `CONFLICT`, `NOT_EVALUATED` = keine Anforderung) hängen **nicht** von der Priorität ab. Die Priorität wirkt nur auf die Folge eines Status: ausgeschlossen wird allein bei zwingendem Zeitraum (Abschnitt 4). Frequenz (`CONFLICT`/`LIMITED`), Einheit (`LIMITED`), Geografie und Identifikatoren (`UNKNOWN`/`LIMITED`) führen in keiner Priorität zu einem Ausschluss.

---

## 6. Ausgabe als Einzelempfehlung (`recommendation_type="single"`)

Erfüllt ein einzelner Datensatz die Anforderungen der Forschungsfrage eigenständig, kann er in Schritt 3 als eigenständige Hauptempfehlung ausgegeben werden:
- **Titel**: `Hauptempfehlung – <Kürzel>` (z. B. *Hauptempfehlung – AUSTA*).
- **Lead-Reason**: Expliziter Hinweis auf Parzimonie:
  > *„Als Hauptempfehlung priorisiert: Deckt alle X dokumentierten Informationsbedarfe der Forschungsfrage eigenständig ab (keine Verknüpfung mit weiteren Datensätzen erforderlich).“*
- **Transparenz**:
  - `covered_needs`: Liste der belegten Bedarfe.
  - `uncovered_needs`: Explizit ausgewiesene offene Bedarfe.
  - `coverage_status`: Vollständige, teilweise oder nicht belegte Abdeckung.
  - Kein Verknüpfungsgraph (GraphView enthält nur den Einzelknoten).
