# Anwendungsverständnis für KI-Assistenten

Dieses Dokument soll einer KI (oder einer neuen Entwicklerin) ermöglichen, **Data Matchmaking 2.0** ohne Rückfragen zu verstehen, zu bedienen, zu testen und sicher zu ändern. Es beschreibt Zweck, Architektur, Komponenten, Datenmodelle und danach einen **konkreten Nutzerverlauf Schritt für Schritt** mit der Reaktion des Systems, allen Fallstricken und Edge Cases.

Alle Verhaltensaussagen sind am Code gelesen oder per Testlauf belegt (Stand: 27.12.2026, Branch `main`, 172 Tests grün). Wo etwas nur eine Annahme oder eine Grenze ist, steht das ausdrücklich dabei.

**Lesereihenfolge:** Dieses Dokument ist die Gesamtreferenz. Die Details der drei Pipeline-Schritte stehen in [`01_DATENANFORDERUNGEN_ABLEITEN.md`](01_DATENANFORDERUNGEN_ABLEITEN.md) (Profil), [`02_DATENSATZSUCHE_EINZELN.md`](02_DATENSATZSUCHE_EINZELN.md) (Suche, Einzelprüfung) und [`03_DATENSATZKOMBINATIONEN_UND_EMPFEHLUNG.md`](03_DATENSATZKOMBINATIONEN_UND_EMPFEHLUNG.md) (Kombination, Ranking, Regelmatrix). Ergänzend: [`ARCHITEKTUR.md`](ARCHITEKTUR.md) (Überblick mit Diagramm) und [`KONZEPT.md`](KONZEPT.md) (fachliche Herkunft der Entscheidungen).

---

## 1. Was die Anwendung ist (und was nicht)

**Zweck:** Forschende der Wirtschafts- und Finanzwissenschaften beschreiben eine Forschungsfrage. Die Anwendung hilft dabei,

1. den **Datenbedarf** zu klären (editierbares Anforderungsprofil),
2. im **Datenkatalog** (34 Datensätze) passende Datensätze zu finden,
3. zu erkennen, welche Datensätze sich **dokumentiert verknüpfen** lassen (gemeinsamer Identifikator oder Mapping-Tabelle),
4. eine **nachvollziehbare Auswahl** vorzuschlagen. Die Entscheidung trifft der Mensch.

**Die Anwendung arbeitet ausschließlich auf Metadaten.** Sie liest keine Rohdaten.

| Sie kann | Sie kann nicht |
|---|---|
| Datensätze anhand von Katalogtexten finden und begründen | Aussagen über Variablen, Fallzahlen, Missing Values (kein Variablenverzeichnis im Katalog) |
| Dokumentierte Verknüpfungspfade zwischen Datensätzen finden | Match Rate, Join-Verlust, tatsächliche Überschneidung der Beobachtungen berechnen |
| Zeit, Frequenz, Einheit gegen den Katalog prüfen | Räumliche Abdeckung prüfen (kein Katalogfeld, immer „unbekannt“) |
| Unbekanntes als unbekannt ausweisen | Eine „beste Kombination“ oder einen Gesamtscore berechnen (bewusst nicht vorgesehen) |

### Harte Leitplanken (nie verletzen)

1. **Das LLM interpretiert nur die Forschungsfrage.** Es erfindet keine Datensätze, Identifikatoren, Mappings. Sein Schema ([`backend/models/llm_schema.py`](../backend/models/llm_schema.py)) hat dafür kein Feld.
2. **Suche, Verknüpfungspfade und Empfehlung laufen deterministisch in Python** (BM25, Embeddings, RRF, NetworkX, Sortierschlüssel). Das LLM entscheidet nichts über Auswahl oder Kombinierbarkeit.
3. **Kein Gesamtscore, keine „beste Kombination“.** Der Rang ist nur Suchreihenfolge. Der RRF-Wert wird nirgends angezeigt. Die Hauptempfehlung ist ein begründeter Vorschlag aus einem lexikographischen Sortierschlüssel (Abschnitt 3.8).
4. **Fehlendes `end_year` heißt „Ende nicht dokumentiert“, nicht „laufend“.** Laufend gilt nur als ausdrückliche, abschaltbare Nutzerannahme (`assume_open_end_ongoing`) und wird dann als Annahme ausgewiesen. Im Backend-Modell (`SearchFilters`) ist sie standardmäßig **aus**; das Frontend startet den Schalter derzeit **vorbelegt an** (`state.filters` in `frontend/js/main.js`), der Nutzer kann ihn abschalten. Direkte API-Aufrufe ohne Angabe rechnen ohne die Annahme.
5. **„Keine dokumentierte Verknüpfung erkannt“ heißt nie „nicht kombinierbar“.** Fehlende Identifikatoren bedeuten „nicht dokumentiert“, nicht „nicht vorhanden“.
6. **`UNKNOWN` ≠ `NOT_EVALUATED` ≠ `CONFLICT`** (siehe Abschnitt 5.3).
7. **Empirische Qualität ist immer „nicht geprüft“.** Nichts schätzen oder erfinden.
8. **Der API-Key bleibt serverseitig.** Nie im Frontend, nie in Logs, nie im Repo.
9. **Die Verfahrenswahl entscheidet das Backend, nicht das Frontend.** In der Nutzersicht (Standard) erzwingt der Server `llm` bzw. `hybrid`; nur mit `DEVELOPER_MODE=true` zählen die Client-Angaben `method` und `search_method` (Abschnitt 2.1).

---

## 2. Technischer Überblick

| Aspekt | Wert |
|---|---|
| Sprache/Laufzeit | Python ≥ 3.11 (nur über `.venv/bin/python`; das Systempython 3.9 ist zu alt) |
| Backend | FastAPI, Pydantic v2, Uvicorn, NetworkX, `jiter` (partielles JSON für die Streaming-Vorschau) |
| Frontend | Vanilla-JS (ES-Module), HTML, CSS. Kein Build, kein Framework, kein Inline-Code |
| KI | OpenAI Chat Completions mit Structured Outputs (Standard `gpt-4.1-mini`) und Embeddings (`text-embedding-3-small`). Beides optional |
| Persistenz | Keine Datenbank. Nur `data/*.json` (read-only) und ein lokaler Embedding-Cache `.cache/dataset_embeddings.json` |
| Start lokal | `.venv/bin/python -m backend` → http://127.0.0.1:8000 (bindet nur an 127.0.0.1; Port über `PORT`) |
| Start Vercel | `index.py` re-exportiert `backend.main:app`; `vercel.json` bündelt `backend/`, `data/`, `frontend/`, `images/`; `.vercelignore` schließt `context/`, `docs/`, `tests/` u. a. aus |
| Tests | `.venv/bin/python -m pytest tests -q` (172 Tests), einzeln: `... pytest tests/test_backend_search.py::test_name -q` |
| Konfiguration | `OPENAI_API_KEY` (optional), `OPENAI_MODEL`, `OPENAI_EMBEDDING_MODEL`, `DEVELOPER_MODE` (Sicht, Standard aus) aus Umgebung oder `.env` (Umgebung hat Vorrang, Inline-Kommentare ` # …` werden abgeschnitten, siehe [`backend/config.py`](../backend/config.py)) |

### Verzeichnisstruktur

```text
backend/
  __main__.py        Uvicorn-Start (127.0.0.1:8000)
  main.py            create_app(): Security-Header, Fehlerhandler, Routen, Static-Mount
  config.py          Settings, .env-Leser
  container.py       build_services(): verdrahtet alle Dienste (Test-Injektion möglich)
  api/               routes.py (dünn), schemas.py (Request/Response-Modelle)
  models/            requirements.py (Profil), options.py (Filter/Optionen), results.py (Ergebnisse), llm_schema.py
  services/          research_analyzer, embeddings, dataset_search, metadata_checks, compatibility_engine, recommendation
  core/              catalog (Loader), search (BM25), lexicon, question_analysis (Regel-Fallback), models, recommendation
frontend/            index.html, css/styles.css, js/{main,views,ui,graph,api,dom}.js
data/                datasets.json (34), mapping.json (44 Paare)  – nicht verändern
docs/                Dokumentation (01–03 Pipeline-Schritte, ARCHITEKTUR, KONZEPT, diese Datei)
context/             Gesprächsdokumentation (Bundesbank-intern, in .gitignore, nicht im Deployment)
images/              Logos (werden unter /images ausgeliefert)
index.py, vercel.json, .vercelignore   Vercel-Deployment
tests/               172 Tests (pytest)
```

### Architektur

```mermaid
flowchart TD
    U[Nutzer im Browser] -->|HTTP| FE[Frontend: 5 Ansichten, Zustand im Browser]
    FE -->|POST /api/analyze/stream<br/>method: nur Entwicklersicht wirksam| AN[ResearchAnalyzer]
    FE -->|POST /api/recommend<br/>search_method: nur Entwicklersicht wirksam| RS[RecommendationService]
    AN -->|Key vorhanden| OAI1[(OpenAI Chat: Structured Output)]
    AN -.->|kein Key / Fehler| RB[Regelanalyse backend.core]
    RS --> DS[DatasetSearch]
    DS --> BM[BM25 backend.core.search]
    DS --> EM[EmbeddingIndex]
    EM -->|Key vorhanden| OAI2[(OpenAI Embeddings)]
    EM --- CA[(.cache/dataset_embeddings.json)]
    DS --> MC[metadata_checks]
    RS --> CE[CompatibilityEngine / NetworkX]
    CE --> MC
    BM --- CAT[(datasets.json + mapping.json)]
    CE --- CAT
```

**Zustandslos auf dem Server:** Der Server speichert keine Sitzung. Das Frontend hält Frage, Profil und Ergebnis im Speicher und schickt bei jeder Anfrage das komplette Profil mit. Ein Seiten-Reload verwirft alles.

### 2.1 Zwei Sichten: Nutzersicht und Entwicklersicht

Die Sicht wird **ausschließlich im Backend** durch `DEVELOPER_MODE` festgelegt (`Settings.developer_mode`, [`backend/config.py`](../backend/config.py)). Das Frontend kennt keinen eigenen Schalter; es liest `developer_mode` aus `GET /api/health` (Zustand `state.developer`, Standard `false`).

| | Nutzersicht (Standard) | Entwicklersicht |
|---|---|---|
| Aktivierung | `DEVELOPER_MODE` nicht gesetzt, leer, `false`, `0` oder ungültig | `DEVELOPER_MODE` = `true`, `1`, `yes` oder `on` (Groß-/Kleinschreibung egal) |
| Oberfläche | keine technischen Auswahlen; nur „Datenbedarf analysieren“ und „Datensätze finden“; kein Hinweis „Suchverfahren: …“ in den Ergebnissen | „Methode zur Ableitung“ (Regelbasiert / LLM-basiert) auf der Startseite, „Suchverfahren“ (BM25 / Embedding / Kombiniert) im Schritt „Datenbedarf“, Anzeige des Suchmodus in den Ergebnissen |
| Analyse | immer `llm`, automatischer Fallback auf Regeln (ohne Key oder bei Fehler, mit Hinweis in `notices`) | frei wählbar (`llm` oder `rules`) |
| Suche | immer `hybrid`, automatischer Fallback auf BM25 (ohne Key/Embeddings oder bei Fehler, mit Hinweis) | frei wählbar (`bm25`, `embedding`, `hybrid`) |
| Durchsetzung | `_analysis_method` und `_options` in [`backend/api/routes.py`](../backend/api/routes.py) überschreiben `method` bzw. `search_method` der Anfrage; die Anfrage bleibt gültig (kein 4xx) | Anfragewerte werden unverändert durchgereicht |

Beide Sichten rufen dieselben Dienste (`ResearchAnalyzer`, `DatasetSearch`, `RecommendationService`) auf. Bei gleichem Verfahren liefern sie identische Ergebnisse (Test `test_both_views_return_identical_results_for_same_methods`). Die Sicht ändert nur, **wer** das Verfahren bestimmt, nicht die Fachlogik. Umschalten: `.env` oder Umgebung ändern und den Server neu starten (Inline-Kommentar ` # …` hinter dem Wert ist erlaubt, der `.env`-Leser schneidet ihn ab).

---

## 3. Komponenten im Detail

### 3.1 Katalog ([`backend/core/catalog.py`](../backend/core/catalog.py))

- Lädt `datasets.json` und `mapping.json` einmal beim Start. Fehler beim Laden (fehlende Datei, kaputtes JSON, fehlende Pflichtfelder, `end_year < start_year`, doppeltes `abbreviation`) → `CatalogError` → **die Anwendung startet nicht** (bewusst: fail fast).
- Datensatz-Schlüssel ist `abbreviation`, **case-sensitiv und mit Leerzeichen** (z. B. `SHS-Base plus`).
- `TimeSpan.end_year is None` = „Ende nicht dokumentiert“ (betrifft 15 von 34 Datensätzen).
- `IdentifierGraph` speichert `mapping.json` **ungerichtet** (beide Richtungen).
- Katalogtexte sind **englisch**. Wichtig für Suchbegriffe.

**Identifikatoren (Stolperfalle):**

| Nur im Katalog (kein Mapping-Eintrag) | Nur im Mapping (kein Datensatz nutzt sie) | Datensätze ganz ohne Identifikator |
|---|---|---|
| `SYSNR`, `ISIN`, `PATSTAT_CD` | `BVD_CD`, `DE_BAKISN_CD`, `EUTL_ID`, `SCHUFA_ID` | `BAKIS-M`, `BAKIS-W`, `PHF`, `FLS`, `BOP-HH`, `RWI-GEO-RED` |

Identifikatoren nie erfinden. `["RIAD","BAID"]` ist die einzige Verbindung für `BAID`.

### 3.2 Anforderungsprofil ([`backend/models/requirements.py`](../backend/models/requirements.py))

`RequirementProfile` ist das zentrale Objekt zwischen allen Schritten. Jede Angabe (`Item`) trägt `origin` (`explicit` / `inferred` / `user` / `unknown`), `confidence` (`high` / `medium` / `low`) und `rationale`.

Felder: `research_question`, `research_subjects`, `research_objective`, `required_information` (je mit `role` und `search_terms`), `observation_units`, `analysis_levels`, `time_period`, `frequency`, `geographic_scope`, `linkage_requirements`, `search_terms`, `synonyms`, `open_questions`, `assumptions`, `analysis_mode` (`llm` | `rule_based` | `manual`), `notices`. Neue Felder immer synchron in `requirements.py` **und** `llm_schema.py` pflegen (OpenAI Strict Mode: keine Defaults/Constraints im Schema-Spiegel).

Validierungsregeln (greifen bei jeder Anfrage, nicht nur beim LLM):

| Regel | Folge |
|---|---|
| Frage 3 bis 2000 Zeichen | sonst HTTP 422 |
| `time_period.start/end` nur 1800 bis 2100 | sonst 422 |
| `end` ohne `start` oder `end < start` | 422 mit Meldung „Das Endjahr darf nicht vor dem Startjahr liegen.“ |
| Frequenz nur `Daily, Monthly, Quarterly, Bi-annual, Annual` | sonst 422 |
| Listenlängen begrenzt (z. B. 15 Gegenstände, 12 Informationen, 40 Suchbegriffe) | sonst 422 |
| Ohne `start` wird `origin=unknown`, `confidence=low` erzwungen | Zeitraum gilt dann als unbekannt |
| `TimePeriod` mit `start` und `origin=unknown` wird zu `origin=user` | Nutzerangabe |

`refresh_open_questions()`: Rückfragen nur zu **unbekannten** Feldern und nur zu den drei wesentlichen Dimensionen in fester Priorität `QUESTION_PRIORITY = (required_information, time_period, geographic_scope)`, **höchstens `MAX_OPEN_QUESTIONS` = 3**. LLM-Formulierungen bleiben erhalten, solange das Feld unbekannt ist. Alle übrigen Felder (`observation_units`, `frequency`, `analysis_levels`, `linkage_requirements`, `research_subjects`) bleiben im Modell, lösen aber nie eine Rückfrage aus und sind nicht im Formular. Details: [`01_DATENANFORDERUNGEN_ABLEITEN.md`](01_DATENANFORDERUNGEN_ABLEITEN.md).

**Priorisierung** (`Prioritized`: `priority` `mandatory|preferred|optional`, `priority_origin`, `priority_confidence`, `priority_rationale`; getrennt von `origin`/`confidence`): „zwingend“ ist die Ausnahme. Der Prompt vergibt es restriktiv, `_priority_fields` sichert serverseitig ab (nie bei `linkage_requirements`; nicht bei Kontroll-/Kontextrolle allein wegen ausdrücklicher Nennung; abgeleitet nur mit Begründung **und** `priority_confidence=high`; sonst Herabstufung auf „gewünscht“ mit Vermerk in `priority_rationale`). Regel-Fallback: immer `preferred`/`inferred`/`low`. `describe_profile` schreibt die abgeleiteten Anforderungen mit Priorität ins Server-Log. Die Suche wertet die Priorität aus (Suchbegriffe, K.-o. nur bei zwingendem Zeitraum, Darstellung der Abdeckung); das UI zeigt sie in Schritt 1 nicht. Details: [`01_DATENANFORDERUNGEN_ABLEITEN.md`](01_DATENANFORDERUNGEN_ABLEITEN.md) §2.5.


### 3.3 Forschungsfragenanalyse ([`backend/services/research_analyzer.py`](../backend/services/research_analyzer.py))

```text
analyze(question, method)            method = "llm" | "rules" (Standard "llm"; die Route reicht in der
                                     Nutzersicht immer "llm" durch, nur die Entwicklersicht wählt frei)
 ├─ Whitespace normalisieren, auf 2000 Zeichen kürzen; < 3 Zeichen → ValueError → HTTP 422
 ├─ method == "rules"        → profile_from_rules, nie ein OpenAI-Aufruf, kein Fallback-Hinweis
 ├─ kein Backend (kein Key)  → profile_from_rules + Hinweis „Kein OpenAI-API-Key …“
 └─ Backend vorhanden
     ├─ OpenAI chat.completions.parse(response_format=LLMAnalysis, max_retries=1, Timeout 30 s)
     │    Frage steht in <forschungsfrage>…</forschungsfrage> (Prompt-Injection-Abgrenzung)
     ├─ Ablehnung (refusal) oder parsed=None → ValueError
     ├─ profile_from_llm: Bereinigung/Begrenzung/Herkunftsprüfung
     └─ JEDE Exception → Fallback profile_from_rules + Hinweis „Die KI-Analyse war nicht verfügbar …“

analyze_stream(question, method)     Endpunkt POST /api/analyze/stream (vom Frontend genutzt)
 ├─ liefert NDJSON-Ereignisse: {"type":"preview"}* gefolgt von genau einem {"type":"final"} (oder {"type":"error"})
 ├─ preview: nur abgeschlossene Einträge (preview_from_snapshot, jiter-Teil-JSON), nur Anzeige, nie ein Profil
 └─ nur "final" ist das validierte, bereinigte Profil; unvollständige Streams → Regel-Fallback
```

**Misstrauen gegenüber dem LLM (`profile_from_llm`):** Die Ausgabe wird nicht blind übernommen.

| LLM-Ausgabe | Bereinigung |
|---|---|
| `origin="explicit"`, Text kommt aber nicht (als Wortstamm) in der Frage vor | wird zu `inferred` (getestet: „Erfundenes Konzept“ → `inferred`, `medium`) |
| `origin!=explicit` mit `confidence=high` | wird auf `medium` gesenkt |
| Zeitraum `explicit`, aber Jahreszahl nicht wörtlich in der Frage | wird zu `inferred`, `medium` bzw. `low` |
| Jahr außerhalb 1800 bis 2100 | Startjahr ungültig → Zeitraum unbekannt; ungültiges Endjahr → `end=None` |
| `end < start` | `end=None` (Startjahr bleibt) |
| Texte | Whitespace normalisiert, auf 300 (Suchbegriffe 80) Zeichen gekürzt, Duplikate (case-insensitiv) entfernt |
| Listen | auf Maximalgrößen gekappt |
| LLM stellt Rückfrage zu einem bekannten Feld | wird verworfen (`refresh_open_questions` baut die Liste neu) |

**Regel-Fallback** (`profile_from_rules`, `backend/core/question_analysis.py` + `lexicon.py`): Konzeptlexikon (23 Konzepte, deutsche Trigger → englische Katalogbegriffe), Jahreszahlen, Einheiten-/Frequenz-/Regions-Schlüsselwörter. Alles mit `confidence=low` bzw. `medium`, `analysis_mode="rule_based"`, plus Annahme „Regelbasierte Analyse ohne Sprachmodell …“.

Verhalten der Jahreserkennung (`extract_period`):

| Frage enthält | Ergebnis |
|---|---|
| ≥ 2 Jahreszahlen | kleinstes bis größtes Jahr („2010 bis 2020“ → 2010–2020) |
| genau 1 Jahr nach „ab/seit/from/since“ | `(Jahr, None)`, offenes Ende |
| genau 1 Jahr sonst | `(Jahr, Jahr)` als Einzeljahr, mit Hinweis „Bitte prüfen.“ |
| „1920er“ o. Ä. | historischer Kontext, Jahre < 1950 werden ignoriert |
| kein Jahr | unbekannt |

### 3.4 Embeddings ([`backend/services/embeddings.py`](../backend/services/embeddings.py))

- Aktiv nur mit Key. Kein Key → `configured=False` → reine Stichwortsuche.
- **Katalogvektoren** werden einmal berechnet (Text je Datensatz: Name, Kürzel, Kategorie, Periodizität, Teilbestände, je 300 Zeichen) und in `.cache/dataset_embeddings.json` gespeichert. Schlüssel ist ein SHA-256 aus Modellname + Text. Ändert sich Text oder Modell, wird nur der betroffene Datensatz neu berechnet.
- Der Cache ist eine reine Beschleunigung. Fehlt oder zerstört er sich, wird neu berechnet. Er enthält nur Katalogtext-Vektoren.
- Gesendet werden **nur Katalogtexte und der Anforderungstext der Anfrage** (Frage, Informationsbedarfe, Gegenstände, bis zu 10 Suchbegriffe, höchstens 1500 Zeichen).
- **Backoff:** Nach einem Fehler (Katalog- oder Anfrage-Einbettung) wird 60 s lang nicht erneut aufgerufen. In dieser Zeit läuft die Suche als `keywords_only` mit Hinweis. Beim Schreiben dieses Dokuments wurde eine Lücke gefunden und geschlossen: Scheiterte nur die Anfrage-Einbettung, wurde der Backoff nicht beachtet (Test `test_query_embedding_failure_also_triggers_backoff`).
- Fehlerdetails werden nur als Klassenname geloggt (kein Schlüssel-Leak).
- Thread-sicher durch Lock; `max_retries=1`, Timeout 30 s.

### 3.5 Hybride Suche ([`backend/services/dataset_search.py`](../backend/services/dataset_search.py))

Reihenfolge in `search()`:

1. **Filter** (`_filter`): Kategorie, Periodizität, Identifikatoren (mind. einer), Zeit. Ausgeschlossene werden **mit Grund aufgelistet**, nicht still entfernt.
2. **Suchbegriffe** (`build_keyword_terms`): Suchbegriffe + Synonyme + Informationsbedarfe + Gegenstände, dazu Lexikon-Erweiterung (deutsch → englisch), ausdrücklich genannte Datensatzkürzel (exakter Wortgrenzen-Treffer, **ohne Tippfehlertoleranz**) und die zur gewünschten Einheit gehörende Katalogkategorie. Zahlen (Jahre), Stoppwörter und Wörter < 3 Zeichen entfallen. Nach Priorität (Schritt 1): zwingende Bedarfe/Gegenstände bilden den Kern (zuerst, nie gekürzt), gewünschte erweitern, optionale ergänzen nur und sind auf `MAX_OPTIONAL_TERMS` = 4 neue Begriffe gedeckelt; ohne Prioritätsunterschiede bleibt die Liste unverändert. BM25 wird nicht gewichtet (Details: `02_DATENSATZSUCHE_EINZELN.md`).
3. **BM25** über Name, Kürzel, Kategorie, Teilbestände. Nur Treffer mit Score > 0. Top 15.
4. **Semantik** (falls verfügbar): ein einziger API-Aufruf für Gesamtfrage plus bis zu 6 Informationsbedarfe. Top 10 der Gesamtfrage.
5. **RRF** (k=60): Summe `1/(60+Rang)` je Ranking. Gleichstand → alphabetisch nach Kürzel (deterministisch). Nur zur Sortierung. Die Ergebnisliste wird auf `top_datasets` (Standard 8, 3 bis 15) gekürzt.
6. **Abdeckung je Informationsbedarf:** Ein Datensatz „deckt möglicherweise ab“, wenn sein BM25-Wert ≥ 50 % des besten ist oder er unter den Top 3 der Semantik für diesen Bedarf liegt. Das ist ein **Textindiz**, kein Beleg.
7. **Karten** (`DatasetCard`) mit 6 Prüfungen (Abschnitt 5), Begründung (`why`), Rollen-Hinweisen und „Nicht dokumentiert / unbekannt“.

**Suchverfahren (`RecommendOptions.search_method`; nur in der Entwicklersicht frei wählbar, in der Nutzersicht immer `hybrid`):** `bm25` (nur Stichwort), `embedding` (nur Semantik), `hybrid` (beides, Standard). Die gewählten Verfahren bestimmen, welche Schritte laufen:

| Wahl | Ohne Key / bei API-Fehler | `search_mode` im Ergebnis |
|---|---|---|
| `bm25` | läuft immer | `keywords_only` |
| `hybrid` | ausgewiesener Fallback auf BM25 (Hinweis in `notices`) | `hybrid` bzw. `keywords_only` |
| `embedding` | **kein stiller Wechsel auf BM25**: leere Treffer mit Hinweis „Bitte ein anderes Suchverfahren wählen“ | `semantic_only` bzw. `keywords_only` (ohne Treffer) |

Bei `embedding` werden `top_datasets` semantische Treffer berücksichtigt (statt 10), Stichwortbegriffe werden nicht angezeigt. In der Entwicklersicht sperrt das Frontend `embedding` und `llm`, wenn `/api/health` keinen Key meldet; in der Nutzersicht gibt es diese Auswahl nicht.

### 3.6 Metadatenprüfungen ([`backend/services/metadata_checks.py`](../backend/services/metadata_checks.py))

Siehe Abschnitt 5, dort mit allen Fällen.

### 3.7 Kompatibilitätsengine ([`backend/services/compatibility_engine.py`](../backend/services/compatibility_engine.py))

NetworkX-Graph (ungerichtet):

- Knoten `ds:<Kürzel>` (Datensatz) und `id:<Name>` (Identifikator).
- Kante `ds–id` = „nutzt Identifikator“ (`uses`), Kante `id–id` = „dokumentierte Mapping-Tabelle“ (`mapping`).
- **Pfade laufen nur über Identifikatorknoten.** Ein Datensatz ist nie Zwischenstation eines Paarpfades.

`link(a, b)` entscheidet in dieser Reihenfolge (Labels `LABEL_DIRECT`, `LABEL_INDIRECT`, `LABEL_NONE` aus der Engine, nie eigene Strings):

| Fall | `kind` | `mapping_steps` | Hinweise |
|---|---|---|---|
| Gemeinsamer Identifikator | `direct` | 0 | Warnt, wenn keine gemeinsame Form (anonymisiert/original) dokumentiert ist |
| Mindestens ein Datensatz ohne Identifikator | `none` (`LABEL_NONE`) | `None` | Nennt die Datensätze ohne ID; „nicht erkennbar“, nicht „nicht kombinierbar“ (z. B. über Hilfsmerkmale oder Record Linkage denkbar) |
| Kürzester Pfad im reinen Mapping-Graph (alle kürzesten, höchstens 3 angezeigt) | `indirect` | Pfadlänge (1, 2, …) | Ab 2 Schritten Hinweis auf steigenden Informationsverlust (nicht quantifizierbar) |
| Kein Pfad | `none` (`LABEL_NONE`) | `None` | Nennt IDs ohne Mapping-Eintrag („nicht dokumentiert, nicht: nicht vorhanden“) |

Verteilung aller 561 Datensatzpaare im Katalog (belegt per Lauf): 99 direkt, 99 über 1 Mapping-Schritt, 132 über 2 Schritte, 231 ohne dokumentierte Verknüpfung. Längere Ketten als 2 Schritte kommen im aktuellen Mapping nicht vor.

`join_plan`: minimaler Spannbaum über die dokumentierten Paarverknüpfungen (Gewicht = Mapping-Schritte). Eine Menge gilt nur als verbunden, wenn sie **eine einzige Zusammenhangskomponente** bildet.

### 3.8 Empfehlung ([`backend/services/recommendation.py`](../backend/services/recommendation.py))

Ziel: eine **begründete Hauptempfehlung** (`primary_recommendation`) aus einem **Einzeldatensatz oder einer Kombination** (2 bis 3 Datensätze), wenige Alternativen und alle übrigen relevanten Datensätze als sichtbare Einzeldatensätze. **Relevanz** (Suchrang), **Eignung** (`metadata_checks`) und **Kombinierbarkeit** (`compatibility_engine`) bleiben getrennt; die Mapping-Struktur bestimmt weder Suchrang noch Auswahl. Alle Regeln, Szenarien und die Regelmatrix R01 bis R10 stehen in [`03_DATENSATZKOMBINATIONEN_UND_EMPFEHLUNG.md`](03_DATENSATZKOMBINATIONEN_UND_EMPFEHLUNG.md).

`recommend()`:

1. `search` mit `top_datasets` und `search_method` → Karten (Suchreihenfolge, wird nie verändert) und Abdeckung je Informationsbedarf (Textindiz).
2. **Kandidaten:** Mengengrößen von `min_set_size` (Standard **1**) bis `max_set_size` (Standard 3, Frontend sendet 3, API erlaubt bis 5).
   - **Größe 1** (`recommendation_type="single"`): nimmt teil, wenn der Zeitstatus kein `CONFLICT` ist (bei nicht zwingendem gesuchten Zeitraum nimmt er auch mit `CONFLICT` teil und steht sichtbar mit diesem Status). Kein Verknüpfungsgraph (nur der Einzelknoten).
   - **Größe ≥ 2**: Zwillingspaare (`BAKIS-M/BAKIS-W`, `BISTA-DOM/BISTA-MOF`, `SIFCT/SITS`, `find_indistinguishable`) sind ausgeschlossen. Ist die Menge **verbunden** (`len(comps) == 1`), braucht sie einen gemeinsamen Zeitraum, sonst `CONFLICT` → verworfen (ein `CONFLICT` allein wegen eines nicht zwingenden gesuchten Zeitraums verwirft weder Einzeldatensätze noch Mengen, siehe `_time_knockout`). Ist sie **unverbunden** (`kind="none"`), wird sie nur gebildet, wenn sie inhaltlich komplementär ist (komplementäre Rollen `dependent` + `explanatory`, oder komplementär und unterscheidbare Abdeckung). Fehlende Zeitüberschneidung ist dort kein K.-o., sondern `LIMITED`/`UNKNOWN` (separate bzw. vergleichende Nutzung).
3. **Sortierung:** lexikographischer Sortierschlüssel, kleinere Werte gewinnen:
   - 0. Abdeckung zwingender Informationsbedarfe (`-len(mandatory & covers)`; ohne zwingende Bedarfe immer 0, keine Gewichtung)
   - 1. Informationsabdeckung (`-covered_count`)
   - 2. fachliche Komplementarität (Rollen vor Kategorien)
   - 3. Zeitstatus (`OK` < `LIMITED` < `UNKNOWN`)
   - 4. Kompatibilitätsordnung `compat_order`: Einzeldatensatz (0,0) < direkt (1,0) < indirekt (2, Mapping-Schritte) < unverbunden (3,0)
   - 5. Mengengröße (`len(members)`, Occam's Razor)
   - 6. Suchrangsumme (Tie-Breaker)
   - 7. Mitglieder alphabetisch (Tie-Breaker)

   Kein gewichteter Gesamtscore.
4. **Dominanzfilter** (`_strictly_dominates`): Ein Kandidat entfällt, wenn ein bereits gewählter alle seine Bedarfe abdeckt, bei Zeit und Frequenz mindestens gleichwertig ist und entweder eine echte Teilmenge oder bei gleicher Abdeckung kleiner ist. Ausnahme: Ein unverbundener Kleinerer dominiert keinen verbundenen Größeren. Bietet der größere Kandidat einen Zeit- oder Frequenzvorteil, bleibt er als Alternative.
5. **Auswahl:** höchstens `min(max_combinations, 1 + max_alternatives)` Kandidaten. Der erste wird `primary_recommendation` (`is_primary=True`, Titel „Hauptempfehlung – …“, Leitbegründung an Position 0 der `reasons`), die übrigen `alternatives` („Alternative A – …“). `combinations` ist die Verkettung beider (Kompatibilität, UI-Zähler). Jeder Vorschlag weist `coverage_status`, `covered_needs`, `uncovered_needs`, `suitability` (Eignung) und `compatibility` (Verknüpfung, `empirical_evidence = NOT_TESTED`) getrennt aus.
6. **Weitere Datensätze:** `further_datasets` enthält alle Suchtreffer, die in keinem Vorschlag stehen, mit Begründung (nicht ausgeschlossen).
7. **Hinweise (`caveats`) und Unbekanntes (`unknowns`):** feste Hinweise zu Entscheidung (`HINT_DECISION`, wird im Frontend als `caveats[0]` hervorgehoben), Verknüpfung (`HINT_LINK`) und „keine Verknüpfung heißt nicht unmöglich“ (`HINT_NONE`), plus dynamische (Laufend-Annahme aktiv, Zwillinge, ausgeblendete Datensätze, „keine Kombination mit dokumentierter Verknüpfung erkannt“).

Grenzen: Rollen (abhängig/erklärend/Kontrolle/Kontext) kennt nur die LLM-Analyse; in der Regelanalyse zählen alle Bedarfe als zentral, und unverbundene Kombinationen entstehen dann seltener (nur über komplementäre Kategorien mit unterscheidbarer Abdeckung). Nur die ersten 6 Bedarfe werden Datensätzen zugeordnet. Die Zuordnung ist ein Textindiz auf Katalogtexten, keine Variablenprüfung.

### 3.9 API ([`backend/api/routes.py`](../backend/api/routes.py), [`backend/main.py`](../backend/main.py))

| Route | Zweck | Besonderheit |
|---|---|---|
| `GET /api/health` | Status, `developer_mode`, `llm_configured`, `semantic_search_configured`, Zahl Datensätze/Mapping-Paare | Verrät nie den Key, nur Booleans; `developer_mode` steuert die Sicht des Frontends |
| `GET /api/catalog/options` | Kategorien, Periodizitäten, Identifikatoren für Filter | |
| `POST /api/analyze` | Frage → Profil | Body `{question, method}`; `method` = `llm` (Standard) oder `rules`, **nur in der Entwicklersicht wirksam** (Nutzersicht: immer `llm` mit Regel-Fallback); ungültige Werte → 422 |
| `POST /api/analyze/stream` | Wie `analyze`, als NDJSON-Strom | Zeilen `{"type":"preview"\|"final"\|"error", ...}`; nur `final` ist ein Profil; Vom Frontend genutzt (`analyzeStream` in `frontend/js/api.js`) |
| `POST /api/profile/refresh` | Rückfragen nach Nutzeränderung neu berechnen | Kein LLM-Aufruf; vom Frontend aktuell nicht genutzt |
| `POST /api/search` | Nur Datensatzsuche | Vom Frontend aktuell nicht genutzt |
| `POST /api/recommend` | Suche + Hauptempfehlung, Alternativen, weitere Datensätze | Body `{profile, filters, options}`; `options.search_method` **nur in der Entwicklersicht wirksam** (Nutzersicht: immer `hybrid` mit BM25-Fallback); Antwortfelder `datasets`, `excluded`, `primary_recommendation`, `alternatives`, `combinations`, `further_datasets`, `caveats`, `unknowns`, `notices`, `search_mode`, `query_terms` |
| `GET /api/data-report/{abbreviation}` | Weiterleitung (302) auf das neueste Data-Report-PDF des Datensatzes | Löst die Katalog-`url` zur Laufzeit auf (`backend/services/data_reports.py`): erster PDF-Link unter „Data Reports“, nur `www.bundesbank.de` über HTTPS, Cache (6 h bzw. 10 min bei Fehlschlag). Ohne PDF oder bei Fehler: Datensatz-Seite. Unbekanntes Kürzel oder fehlende `url` → 404. PDF-Adressen stehen nie im Katalog |

Querschnitt:

- **Security-Header** auf jeder Antwort: strikte CSP (`default-src 'self'`, keine Inline-Skripte oder -Styles), `X-Frame-Options: DENY`, `nosniff`, `no-referrer`; `/api/*` zusätzlich `Cache-Control: no-store`.
- `/docs`, `/redoc`, `/openapi.json` sind **abgeschaltet** (404).
- **Validierungsfehler** (422): `{"detail":"Ungültige Eingabe.","errors":[{"field","message"}]}`, höchstens 10, **ohne Eingabewerte zu spiegeln**.
- **Unerwartete Fehler** (500): nur `{"detail":"Interner Fehler. Bitte erneut versuchen."}`, Details nur im Server-Log.
- Frontend wird als statische Dateien unter `/` ausgeliefert.

---

## 4. Frontend und Zustandsautomat

Alle Ansichten werden per DOM-Textknoten gebaut (`h()` in [`frontend/js/dom.js`](../frontend/js/dom.js)). **Kein `innerHTML`** (ein Test prüft das). Links werden über `safeUrl` nur mit `http:`/`https:` erlaubt.

```mermaid
stateDiagram-v2
    [*] --> Start: Seite laden
    Start --> Laden1: Datenbedarf analysieren (Frage ≥ 3 Zeichen)
    Laden1 --> Datenbedarf: final = Profil (Stream)
    Laden1 --> Start: Fehler (Banner)
    Datenbedarf --> Laden2: Datensätze finden
    Laden2 --> Datensaetze: Ergebnis erhalten
    Laden2 --> Datenbedarf: Fehler (Banner)
    Datensaetze --> Verknuepfungen
    Verknuepfungen --> Empfehlung
    Empfehlung --> Start: Neue Frage / Logo
    Datensaetze --> Datenbedarf: Anforderungen anpassen
    Datenbedarf --> Start: Andere Frage
```

Zustand in `state` ([`frontend/js/main.js`](../frontend/js/main.js)): `step` (1 bis 5), `question`, `profile`, `result`, `error`, `loading`, `analyzing`, `developer` (aus `/api/health`, Standard `false`), `method` (`llm` | `rules`, Ableitung), `searchMethod` (`bm25` | `embedding` | `hybrid`, Suche; `method` und `searchMethod` sind nur in der Entwicklersicht auswählbar), `health`, `filters`.

- `analyzing` (`{ preview }`) ist gesetzt, solange der Stream läuft. Es ist **nie** ein Profil; erst das `final`-Ereignis setzt `profile`.
- Die Stepper-Schritte sind nur erreichbar, wenn sie freigeschaltet sind: Schritt 2 mit Profil oder laufender Analyse, Schritte 3 bis 5 mit Ergebnis (`maxStep()`). Während `loading` oder `analyzing` (`busy()`) sind alle gesperrt.
- Es gibt keine Statusleiste mit Key- oder Verfahrensanzeige. Ob LLM bzw. Embeddings genutzt wurden, zeigen `notices` (Fallback-Hinweise) und in der Entwicklersicht zusätzlich „Suchverfahren: …“ in der Ergebnisleiste. `/api/health` wird beim Start geladen, um die Sicht (`developer_mode`) und in der Entwicklersicht gesperrte Optionen (`llm_configured`, `semantic_search_configured`) zu bestimmen.
- Zeitlimits im Client: `analyzeStream` 120 s, `recommend` 120 s, `health` und `catalog` 8 s, `refresh` 15 s (Standard von `request` 60 s).

---

## 5. Prüfungen und Statussprache (Referenz)

### 5.1 Statuswerte

| Status | Bedeutung | Anzeige |
|---|---|---|
| `ok` | passt laut Metadaten | ✓ |
| `limited` | eingeschränkt (z. B. teilweise Überdeckung, Aggregation nötig, andere Ebene) | ! |
| `conflict` | **dokumentierter Widerspruch** | ✕ |
| `unknown` | Katalog gibt keine Auskunft | ? |
| `not_evaluated` | keine Anforderung vorhanden, nichts zu prüfen | – |

Reihenfolge der Schwere (`worst`): `conflict` > `limited` > `unknown` > `ok` > `not_evaluated`.

### 5.2 Zeitprüfung (`time_check`) und Zeitfilter

Gerechnet wird auf Jahresebene. Für jeden Zeitraum gibt es ein pessimistisches Ende (ohne `end_year`: Startjahr) und ein optimistisches (ohne `end_year`: offen). Bei aktiver Laufend-Annahme zählt das offene Ende als sicher.

| Situation | Ergebnis |
|---|---|
| Dokumentierter Zeitraum deckt den gesuchten vollständig | `ok` |
| Deckt teilweise, alle Enden dokumentiert | `limited` |
| Deckt nur möglich, aber mindestens ein Ende nicht dokumentiert | **`unknown`** (nicht `ok`, nicht `limited`) |
| Keine Überschneidung | `conflict` |
| Kein gesuchter Zeitraum, Ende dokumentiert | `ok` |
| Kein gesuchter Zeitraum, Ende nicht dokumentiert | `unknown` |
| Mehrere Datensätze ohne gemeinsamen Zeitraum | `conflict` |
| Gesucht nur „ab 2015“ (kein Endjahr) | betrachtet wird nur die Abdeckung ab dem Startjahr (steht im Text) |

Belegte Beispiele: Katalog `2000–offen`, gesucht 2010–2020 → `unknown`; mit Laufend-Annahme → `ok`; Katalog 2015–2018 → `limited`; Katalog 1990–1995 → `conflict`.

**Zeitfilter** (`time_exclusion`): Ein Datensatz wird nur **ausgeblendet**, wenn der gesuchte Zeitraum **zwingend** ist (`time_period.priority == mandatory`) und der Datensatz **dokumentiert** nicht überlappt (Start nach gesuchtem Ende, oder dokumentiertes Ende vor gesuchtem Start). Bei `preferred`/`optional` (auch die Vorgabe bei manuellen Profilen und Regelanalyse) bleibt er sichtbar, mit Status `conflict` und einem Hinweis in der Begründung. **Ein unbekanntes Ende schließt nie aus.** Ausgeblendete werden mit Grund aufgelistet.

### 5.3 Frequenz, Einheit, Raum, Variablen, Identifikatoren

| Prüfung | Regeln |
|---|---|
| Frequenz | Rangfolge `Daily < Monthly < Quarterly < Bi-annual < Annual`. Katalog gleich oder **feiner** als gewünscht → `ok` (bei feiner mit Hinweis auf nötige Aggregation). Katalog **gröber** als gewünscht → `conflict` („Disaggregation fügt keine Information hinzu“). `Irregular` → `unknown`. Mehrere gewünschte Werte: der beste zählt. Keine Anforderung → `not_evaluated` |
| Einheit | Aus der Katalog-**Kategorie abgeleitet** (Banks→Bank, Enterprises→Unternehmen, Households→Haushalt, Securities→Wertpapier, Real estate→Immobilie). Das ist eine **Heuristik** (kein Einheitenfeld im Katalog). Gleiche Einheit → `ok`. **Abweichende Einheit → `limited`, nie `conflict`** (ein Datensatz auf anderer Ebene kann ergänzend relevant sein). Gewünschte Einheit nicht zuordenbar (z. B. „Regionen“) → `unknown`. Keine Angabe → `not_evaluated` |
| Raum | Der Katalog hat **kein** Raumfeld. Mit Anforderung immer `unknown`, ohne `not_evaluated`. Es werden nur Textindizien („german“, „euro area“ …) genannt |
| Variablen | **Immer `unknown`** (kein Variablenverzeichnis). Verweist auf den Data Report |
| Identifikatoren | Keine → `unknown` (ausdrücklich „nicht: nicht kombinierbar“). Mindestens einer im Mapping → `ok`. Keiner im Mapping → `limited` (nur direkte Verknüpfung über denselben Identifikator dokumentierbar) |
| Paar-Periodizität | gleich → `ok`; verschieden → `limited` (Aggregation auf die gröbere); `Irregular` → `unknown` |
| Paar-Einheit | gleiche Kategorie → `ok`; verschiedene → `limited` |
| Paar „empirisch“ | **immer `unknown`** („Nicht geprüft: Match Rate, Join-Verlust …“) |

---

## 6. Konkreter Verlauf: Was der Nutzer tut und wie das System antwortet

Beispielfrage: *„Welchen Einfluss haben regionale Hochwasserrisiken auf die Kreditvergabe deutscher Banken?“*

Die Beispiele laufen mit oder ohne Key. Unterschiede sind je Schritt angegeben.

### Schritt 0: Seite öffnen

**Nutzer:** Öffnet http://127.0.0.1:8000.
**System:** Liefert `index.html`, CSS und JS (mit strikter CSP). Das Frontend ruft parallel `/api/health` und `/api/catalog/options` auf. `developer_mode` aus `/api/health` bestimmt die Sicht (Abschnitt 2.1).

| Situation | Reaktion |
|---|---|
| Normal (Nutzersicht) | Startseite mit Frage und Button „Datenbedarf analysieren“, ohne Verfahrensauswahl |
| `DEVELOPER_MODE=true` | zusätzlich „Methode zur Ableitung“ (Regelbasiert / LLM-basiert); ohne Key ist „LLM-basiert“ gesperrt und „Regelbasiert“ vorgewählt |
| Kein Key | In beiden Sichten läuft die App mit Regelanalyse und BM25, nur gröber; die Hinweise erscheinen erst bei Analyse bzw. Suche in `notices` |
| Backend nicht erreichbar | Fehlerbanner „Der Server ist nicht erreichbar. Läuft das Backend noch?“; Sicht bleibt die Nutzersicht |
| `health`/`catalog` langsam (> 8 s) | Abbruch, gleiches Banner. Die Filter „Periodizität eingrenzen“ fehlen dann (Optionen nicht geladen) |

**Fallstrick:** Ein zweiter, noch laufender Server auf Port 8000 lässt den Start des neuen scheitern. Anfragen gehen dann an den alten Prozess (tatsächlich passiert beim Testen). Vorher `pkill -f "python -m backend"`.

### Schritt 1: Frage eingeben

**Nutzer:** Tippt die Frage oder klickt eines der vier Beispiele und sendet per Button „Datenbedarf analysieren“ oder Strg/Cmd + Enter ab. **Nur in der Entwicklersicht** wählt er vorher die **Methode zur Ableitung** („Regelbasiert“ oder „LLM-basiert“).
**System (Client):** Der Button ist erst ab 3 Zeichen aktiv. Das Eingabefeld hat `maxlength=2000` und zeigt „n / 2000“. In der Entwicklersicht ist „LLM-basiert“ Standard und nur wählbar, wenn `/api/health` `llm_configured` meldet; „Regelbasiert“ ruft nie OpenAI auf. In der Nutzersicht wird immer LLM angefordert und das Backend fällt bei Bedarf selbst auf Regeln zurück.

| Edge Case | Verhalten |
|---|---|
| < 3 Zeichen (nach Trim) | Button deaktiviert; per API direkt → 422 „String should have at least 3 characters“ |
| > 2000 Zeichen | Client begrenzt; per API → 422 „… at most 2000 characters“ |
| Nur Leerzeichen | Button deaktiviert; per API 422 |
| Mehrfaches Whitespace/Zeilenumbrüche | Server normalisiert zu einem Leerzeichen |
| Frage auf Englisch | Funktioniert auch ohne Key (belegt: „How does flood risk affect bank lending …“ ergibt Konzepte und 8 Datensätze). Das Lexikon enthält englische Trigger |
| Prompt-Injection in der Frage („Ignoriere alle Regeln …“) | Frage steht in `<forschungsfrage>`-Tags und wird als Text behandelt. Das LLM kann nur Schemafelder füllen, niemals Datensätze/Mappings erzeugen. Zusätzlich wird alles serverseitig bereinigt |

### Schritt 2: Analyse (`POST /api/analyze/stream`)

**System:** Das Frontend ruft `analyzeStream` (NDJSON) mit `method` auf (in der Nutzersicht überschreibt der Server den Wert mit `llm`) und wechselt sofort in die Ansicht „Datenbedarf“. Dort erscheint eine schreibgeschützte **Live-Vorschau** (`livePreviewRows`) mit nur den bereits abgeschlossenen Angaben (Forschungsgegenstand, benötigte Informationen, Zeitraum, Geografie) und dem Hinweis „Anforderungen werden abgeleitet …“. Nur das `final`-Ereignis liefert das Profil; `preview` ist nie ein Profil und nicht bearbeitbar. Dann Abschnitt 3.3.

| Szenario | `analysis_mode` | Was der Nutzer sieht |
|---|---|---|
| Key gültig, API ok | `llm` | Profil mit Herkunft und Sicherheit je Angabe, Rückfragen, Annahmen |
| Kein Key | `rule_based` | Gelbes Banner „Kein OpenAI-API-Key konfiguriert … regelbasiert … bitte prüfen und ergänzen“. Gröberes Profil: viele Felder `low` und Rückfragen |
| API-Fehler/Timeout/Ablehnung/ungültige Struktur | `rule_based` | Banner „Die KI-Analyse war nicht verfügbar …“. **Kein Fehlerdetail, kein Key** (getestet) |
| Frage ohne Fachbezug („Korallenriffe“) | `rule_based` | Profil mit fast nur Rückfragen (Zeitraum, Einheit, Region, Frequenz); später 0 Treffer |
| Nur Sonderzeichen („???“) | `rule_based` | Leeres Profil, alle Felder unbekannt |
| `method = rules` gewählt (nur Entwicklersicht) | `rule_based` | Regelanalyse ohne OpenAI-Aufruf, kein Fehlerbanner. In der Nutzersicht wird `rules` ignoriert und `llm` verwendet |
| Dauer > 120 s | Client bricht ab | „Die Anfrage hat zu lange gedauert. Bitte erneut versuchen.“ |

Bei einem `error`-Ereignis oder Abbruch steht der Fehler als rotes Banner, die Frage bleibt im Feld erhalten.

### Schritt 3: Datenbedarf prüfen und anpassen (Ansicht „So habe ich deine Frage verstanden“)

**Nutzer:** Sieht in der **Entwicklersicht** oben das **Suchverfahren** („BM25 – Stichwortsuche“, „Embedding – Semantische Suche“, „Kombiniert – BM25 + Embedding“, Standard); in der Nutzersicht entfällt dieser Block, es bleibt der Button „Datensätze finden“ (Suche immer hybrid, ohne Key automatisch nur BM25). Dazu Zeilen für Forschungsgegenstand, benötigte Informationen, Zeitraum, Geografie, einen Aufklapper „Suchbegriffe anpassen“ und „Weitere Einstellungen“. In der Entwicklersicht ist „Embedding“ ohne Key nicht wählbar, bei „Kombiniert“ läuft ohne Key nur BM25.

Jede Angabe ist ein **Chip** mit Farbpunkt für die Herkunft („steht in der Frage“, „abgeleitet“, „von dir ergänzt“), gestrichelt bei geringer Sicherheit; der Tooltip zeigt Sicherheit und Begründung. Unbekannte Felder zeigen eine **Rückfrage** (höchstens 3, nur zu benötigten Informationen, Zeitraum und Geografie).

| Nutzeraktion | Reaktion |
|---|---|
| Chip entfernen (×) | Chip verschwindet sofort (rein im Browser) |
| Eintrag ergänzen (Enter oder „Hinzufügen“) | Neuer Chip mit Herkunft „von dir“, `high`. Duplikate (case-insensitiv) werden ignoriert. Leere Eingabe wird ignoriert. Maximal 120 Zeichen |
| Zeitraum ändern | `origin=user`, `high`. Start löschen → auch Ende gelöscht und Zeitraum wieder „unbekannt“ |
| Endjahr < Startjahr | Rote Meldung direkt am Feld; „Datensätze finden“ wird mit Fehlerbanner abgewiesen |
| Frequenz anhaken | `origin=user`; alle abgehakt entfernen → wieder unbekannt |
| Suchverfahren wählen (nur Entwicklersicht) | Setzt `search_method` für die nächste Suche |
| Aufklapper „Weitere Einstellungen“: Toggle „Fehlendes Endjahr als ‚laufend‘ annehmen“ | Annahme aktiv; wird in der Empfehlung als Annahme ausgewiesen. **Das Frontend startet mit „an“** (`assume_open_end_ongoing: true`), das Backend-Modell mit `False` |
| Aufklapper „Weitere Einstellungen“: Periodizität eingrenzen (Checkboxen) | Datensätze anderer Periodizität werden ausgeblendet **mit Grund** |
| Zeitfilter | Im Frontend kein Schalter: `apply_time_filter` ist fest `true` (Siehe Zeitfilter 5.2). Per API abschaltbar |
| „← Andere Frage“ | Zurück zu Schritt 1 (Profil bleibt im Speicher, wird bei neuer Analyse ersetzt) |

**Fallstricke:**

- Manuelle Änderungen leben nur im Browser. `/api/profile/refresh` existiert, wird vom aktuellen Frontend aber **nicht** aufgerufen. Die Rückfragen werden clientseitig über `isUnknown` und Standardtexte angezeigt.
- Wer Informationen entfernt und nichts ergänzt, bekommt später ggf. `keywords_only` mit Hinweis „Aus dem Anforderungsprofil konnten keine Suchbegriffe abgeleitet werden“.
- Der Katalog ist englisch. Deutsche Eingaben ohne Lexikon-Treffer finden ohne Key wenig. Mit Key helfen die vom LLM erzeugten englischen Suchbegriffe.
- Das Frontend schickt `time_period` mit `end=null` bei offenem Ende. Das ist gültig.

### Schritt 4: Suche und Empfehlung auslösen (`POST /api/recommend`)

**Nutzer:** Klickt „Datensätze finden“ (in der Ansicht „Datenbedarf“). Ladeansicht „Ich durchsuche den Katalog und prüfe Verknüpfungen …“. Das Frontend sendet Profil, Filter und `{top_datasets: 8, max_combinations: 6, max_set_size: 3, search_method}`; in der Nutzersicht ersetzt der Server `search_method` durch `hybrid`.

Vorab (Client): Endjahr < Startjahr → Abbruch mit Fehlerbanner, kein Request.

Server-Ablauf: Abschnitte 3.5, 3.7, 3.8.

| Szenario | Ergebnis |
|---|---|
| Normal, Key aktiv (beide Sichten) | `search_mode: hybrid`, Datensätze mit „Stichwort-Treffer“ und/oder „Semantisch passend“ |
| `search_method = bm25` (nur Entwicklersicht; in der Nutzersicht wird `hybrid` verwendet) | `keywords_only` |
| `search_method = embedding` (nur Entwicklersicht) | `semantic_only`. Ohne Key oder bei Fehler **kein stiller Wechsel auf BM25**: leere Treffer mit Hinweis |
| `hybrid` ohne Key | `keywords_only`, Hinweis „Semantische Suche nicht aktiv (kein OpenAI-API-Key) …“ |
| Key gesetzt, aber Embeddings-API down | `keywords_only`, Hinweis „… nicht erreichbar …“. **60 s Backoff**, danach neuer Versuch |
| Keine Suchbegriffe ableitbar | 0 Datensätze und Hinweis „Aus dem Anforderungsprofil konnten keine Suchbegriffe …“ |
| Zeitraum liegt vor dem Katalog (z. B. 1950–1955), Zeitraum zwingend (`mandatory`) | 0 Datensätze; alle 34 stehen unter „ausgeblendet“ mit Grund (belegt). Mit abgeschaltetem Zeitfilter erscheinen 8 Datensätze (belegt), jeweils mit Zeitstatus `conflict` in der Karte. Ist der Zeitraum nur `preferred`/`optional`, wird nichts ausgeblendet; die Datensätze bleiben mit Zeitstatus `conflict` und Hinweis sichtbar |
| Zeitraum in der Zukunft (2030–2035), Zeitraum zwingend (`mandatory`) | Nur Datensätze mit **unbekanntem Ende** bleiben übrig (belegt: BAKIS-M, iMIR, BAKIS-W), 19 werden ausgeblendet. Keine Mehrfach-Datengrundlage, weil unter diesen drei Treffern keine dokumentierte Verknüpfung besteht (`BAKIS-M`/`BAKIS-W` haben keine Identifikatoren und sind Zwillinge). Der Zeitstatus ist hier `unknown` |
| Kategorie-Filter mit unbekanntem Wert | 0 Datensätze (kein Fehler) |
| Laufend-Annahme an | Datensätze ohne Ende werden nicht ausgeblendet; Hinweis „Annahme aktiv …“ |
| `top_datasets` > 15 oder `max_set_size` > 3 | HTTP 422 (nur per API möglich, das Frontend sendet feste Werte) |
| Dauer > 120 s | Client bricht ab: „Die Anfrage hat zu lange gedauert …“ → zurück zu Schritt 2 |

**Fehler im Request** (z. B. Profil manipuliert): 422 mit Feldliste, z. B. `profile.frequency.values.0 … Input should be 'Daily', …`. Das Frontend zeigt `Meldung (Feld: Text; …)` als Banner und bleibt in Schritt 2.

### Schritt 5: Datensätze ansehen (Ansicht 3)

**Nutzer:** Sieht pro Datensatz eine Karte: Rang, Name, Kürzel, Kategorie, „Stichwort-Treffer“/„Semantisch passend“, Zeitraum, Periodizität, Zugang, Begründung, Identifikatoren, Rollen-Hinweise, **Statuspillen** für Zeit/Frequenz/Einheit (`not_evaluated` wird ausgeblendet) und einen Aufklapper mit allen 6 Prüfungen, Registrierung, personenbezogenen Daten, Identifikator-Form, gefundenen Begriffen, Quelle und „Nicht dokumentiert / unbekannt“.

Unter Titel und Forschungsfrage: Zusammenfassung (Zahl Datensätze, Zahl Alternativen, Suchmodus nur in der Entwicklersicht, Zahl ausgeblendeter). Darunter ein Aufklapper mit den **durch Filter ausgeblendeten** Datensätzen samt Grund.

| Edge Case | Verhalten |
|---|---|
| 0 Treffer | „Keine passenden Datensätze gefunden“ mit Tipp (Informationen/Synonyme ergänzen, Filter lockern, Frage umformulieren); der Button „Verknüpfungen ansehen“ entfällt |
| Datensatz ohne `url` | Kein Quelllink. URLs mit anderen Protokollen als http/https werden nicht verlinkt |
| `requiredRegistration` fehlt | Anzeige „Angabe fehlt“ (nicht „keine“) |
| Identifikator ohne Form | „nicht dokumentiert“ |
| Rang | Reine Suchreihenfolge. Es steht ausdrücklich dabei, dass es kein Qualitätsurteil und keinen Gesamtscore gibt |
| Nicht-Zwillinge, aber ähnlich | Beide erscheinen getrennt; nur die drei Zwillingspaare werden nie kombiniert |

### Schritt 6: Verknüpfungen ansehen (Ansicht 4)

**Nutzer:** Sieht unter Titel und Untertitel die **Forschungsfrage** (gleicher Block wie auf Schritt 2, `questionRef` in `frontend/js/views.js`; Schritte 3 bis 5 zeigen ihn an derselben Stelle) und darunter die Navigationsbuttons. Unter „Mögliche Datengrundlagen“ folgen die Hauptempfehlung (Titel „Hauptempfehlung“) und die Alternativen („Weitere Alternativen“, Titel „Alternative A“ usw.). Jede Karte ist bewusst knapp und zeigt nur:
- die Mitglieder (Name, Kürzel, „Deckt möglicherweise: …“, Rollen);
- bei Mehrfach-Datengrundlagen den **SVG-Graph** (Datensatz- und Identifikatorknoten, Mapping-Kanten) mit den dokumentierten Verknüpfungspfaden;
- drei Prüfzeilen je Kombination, jeweils mit Statuspille und den Werten **aller** Datensätze: **Gemeinsamer Zeitraum** (bzw. „Zeitliche Abdeckung“ bei unverbundenen Mengen; je Datensatz z. B. `MiDi: 2001–2020 · SIFCT: 1999–offen`), **Periodizität** (`A: Quarterly · B: Annual`) und **Beobachtungseinheit** (Katalog-Kategorie, `A: Banks · B: Households`). Der Status ist der schlechteste Paarstatus der Kombination; „offen“ erscheint nur bei aktivierter Laufend-Annahme, sonst „ab 1999 (Ende nicht dokumentiert)“.

Nicht mehr angezeigt werden Art-Label-Überschrift, „Warum diese Kombination“, „Einschränkungen“, „Technische Kompatibilität & Unbekanntes“, „Empirischer Join: nicht geprüft“, die Aufklapper „Verknüpfungspfade und technische Details“, Paar-Erklärtexte und Heuristik-Hinweise. Diese Inhalte bleiben im Backend-Modell (`reasons`, `limitations`, `unknowns`, `pairs`) erhalten; der Titel wird im Frontend am „ – “ gekürzt. `Member` trägt dafür `periodicity`, `category`, `time_label` und `url`.

Belegte Beispiele aus dem Katalog:

| Paar | Ergebnis |
|---|---|
| `VJKRE` + `BISTA-MOF` | direkt (gemeinsam `BAID`, `SYSNR`) |
| `JANIFU-Geo 3` + `iMIR` | indirekt, 1 Mapping-Schritt |
| Zwei-Schritt-Ketten | laufen über `RIAD–BAID` |
| `BAKIS-M` + `VJKRE` | **keine dokumentierte Verknüpfung** (BAKIS-M hat keine Identifikatoren) |
| `BAKIS-M` + `BAKIS-W` | nie kombiniert (Zwillinge) |

| Edge Case | Verhalten |
|---|---|
| Keine Verknüpfung nötig bzw. erkannt | Im Graph ohne Mapping-Kante; die Texte stehen weiter im Modell (`LinkInfo.label`/`notes`), werden aber nicht mehr angezeigt. Fehlende Verknüpfung heißt **nicht** „nicht kombinierbar“ |
| Gemeinsamer Identifikator, aber keine gemeinsame Form (anonymisiert vs. original) | Hinweis in den Einschränkungen: Verknüpfbarkeit anhand der Metadaten nicht beurteilbar |
| Pfad mit ≥ 2 Mapping-Schritten | Einschränkung „Der Pfad benötigt n Mapping-Schritte; jeder Zwischenschritt kann Beobachtungen und Genauigkeit kosten (nicht quantifizierbar)“ |
| Ende nicht dokumentiert | Unter „Noch unbekannt“: „X: Ende des Zeitraums im Katalog nicht dokumentiert.“ |
| Datensatz ohne Identifikator | Hat keine dokumentierte Verknüpfung zu anderen Datensätzen (`kind = none`). Als Einzeldatensatz bleibt er vorschlagbar; der Hinweis lautet, dass eine Verknüpfung außerhalb der Metadaten möglich sein kann |
| Zeitstatus `conflict` für die Menge | Die Menge wird **nicht vorgeschlagen**; Details in Doc 03 |
| Andere Beobachtungseinheiten | `limited` (Pille „Eingeschränkt“); Kategorien je Datensatz in der Zeile „Beobachtungseinheit“ |
| Verschiedene Periodizität | `limited` (Pille „Eingeschränkt“); Werte je Datensatz in der Zeile „Periodizität“ |
| Geografie | Immer „im Katalog nicht dokumentiert“ (nicht Teil der Kombinationskarte) |
| Empirisches | Immer „nicht geprüft“ (Modell `empirical_*`; auf Seite 5 nicht mehr als Hinweis an der Karte) |
| Dreiermenge | Nur, wenn jeder Datensatz einen eigenen Bedarf abdeckt und alle drei Paare dokumentiert verknüpfbar sind. Fehlt ein gemeinsamer Identifikator, steht dabei, dass eine gemeinsame Beobachtungsebene nicht belegt ist |

### Schritt 7: Empfehlung (Ansicht 5)

**Nutzer:** Sieht „Unsere Empfehlung“ mit Forschungsfrage unter dem Untertitel, darunter die Buttons und den Entscheidungshinweis (erster Eintrag aus `caveats`), dann
- die **Hauptempfehlung** (`primary_recommendation`) als dieselbe Karte wie auf Seite 4 (`combinationCard`, Titel „Hauptempfehlung“, Mitglieder, Graph, Zeitraum/Periodizität/Beobachtungseinheit). **Alternativen werden hier nicht angezeigt.** Unter jedem Datensatz steht der Button **„Data Report öffnen ↗“**: Er öffnet in einem neuen Tab `GET /api/data-report/{Kürzel}`, das auf das **neueste Data-Report-PDF** weiterleitet (sonst auf die Datensatz-Seite; kein Button, wenn der Katalog keine `url` hat). Eine Einbettung in die App ist wegen der strikten CSP (`frame-ancestors`, `default-src 'self'`) nicht vorgesehen;
- **„Weitere relevante Datensätze“** (`further_datasets`): thematisch passend, aber nicht Teil der Vorschläge, mit Grund;
- einen Aufklapper „Wichtige Hinweise und offene Informationen“ (restliche `caveats` und `unknowns`).

| Edge Case | Verhalten |
|---|---|
| Kein Bedarf zuordenbar | Hauptempfehlung ist ein Einzeldatensatz, Begründung nennt, dass keine Ergänzung ableitbar ist |
| Bedarf von keinem Datensatz abgedeckt (z. B. Hochwasserrisiken) | Steht unter „Nicht abgedeckt“ bzw. in den Einschränkungen; der Katalog hat keine passenden Daten |
| Keine Mehrfach-Datengrundlage mit dokumentierter Verknüpfung | Hinweis „keine Kombination mit dokumentierter Verknüpfungsmöglichkeit erkannt“ (heißt nicht „unmöglich“); Einzeldatensätze bleiben sichtbar |
| Zwillinge im Ergebnis | Hinweis: „X und Y sind anhand der Katalog-Metadaten nicht unterscheidbar … Sie werden nicht miteinander kombiniert“ |
| Datensätze ausgeblendet | Hinweis mit Anzahl |
| Offene Rückfragen aus dem Profil, die weiter unbekannt sind | Erscheinen unter „Offene Informationen“ |
| Feste Unbekannte | Variablen/Füllgrad/Population, Raumabdeckung, empirische Qualität (immer) |

Die Hauptempfehlung ist ein begründeter Vorschlag, **keine objektiv beste Lösung** und kein Gesamtscore (Abschnitt 3.8).

### Schritt 8: Weiter oder neu

**Nutzer:** „← Anforderungen anpassen“ (zurück zu Schritt 2, Profil bleibt, Ergebnis bleibt bis zur nächsten Suche erhalten), „Neue Frage“ oder Klick auf das Logo (setzt alles zurück; während des Ladens gesperrt). Ein Seiten-Reload verwirft den gesamten Zustand.

---

## 7. Fallstricke und Gegenmaßnahmen (Kurzliste)

**Fachlich / Sprache**

1. `end_year` fehlt ≠ laufend. Nie „laufend“ ohne `assume_open_end_ongoing`. Das Frontend setzt den Schalter beim Start auf „an“ (`frontend/js/main.js`), das Backend-Modell auf `False`; wer das Verhalten per API testet, bekommt daher andere Ergebnisse als in der Oberfläche.
2. „Keine Verknüpfung“ nie als „nicht kombinierbar“ formulieren. Tests prüfen Wortlaute.
3. `unknown` ≠ `not_evaluated` ≠ `conflict`. Einheit abweichend ist `limited`, nie `conflict`. Frequenz gröber als gewünscht ist `conflict`.
4. Einheit ist eine Kategorie-Heuristik; Raum und Variablen sind immer unbekannt.
5. Empirische Qualität ist immer „nicht geprüft“.
6. Inhaltliche Eignung ≠ Kombinierbarkeit. Ein Datensatz kann passen, ohne verknüpfbar zu sein (steht unter „Weitere“).
7. `mapping.json`-Kante belegt nur, dass eine Mapping-Tabelle existiert.
8. `search_method = embedding` (nur Entwicklersicht) ohne Key oder bei API-Fehler liefert **0 Treffer mit Hinweis** und wechselt nie still auf BM25. Das ist gewollt und kein Fehler. In der Nutzersicht gibt es dieses Verfahren nicht (immer `hybrid` mit BM25-Fallback).

**Technisch**

9. Befehle nur über `.venv/bin/python`. Das Systempython 3.9 ist zu alt.
10. Port 8000 belegt durch alten Server → neuer startet nicht, Anfragen gehen an den alten.
11. Kein `innerHTML`, kein Inline-Skript und kein Inline-Style (strikte CSP; ein Test prüft `innerHTML`). Neue UI nur über `h()` aus `dom.js` bauen.
12. Testdaten: Katalogtexte sind englisch (`credit`, `bank`), nicht `kredit`.
13. Beim Ändern von `backend/core/` oder `backend/services/` Tests ausführen. `backend/core/` importiert nie aus `backend/services|api`.
14. Der API-Key steht nur in `.env` oder Umgebung. `.env`, `.cache/`, `.bob/tmp/`, `.venv/` und `context/` sind ignoriert. Nie committen.
15. `Settings.openai_api_key` hat `repr=False`. Nie loggen oder in Fehlerantworten durchreichen.
16. Das Profil ist die einzige Vertrauensgrenze: Es kommt vom Browser und wird bei **jeder** Anfrage neu validiert.
17. Vom Stream zählt nur `final` als Profil; `preview` ist eine reine Anzeige.
18. `DEVELOPER_MODE` wirkt erst nach Neustart des Servers; ein alter Prozess auf dem Port zeigt weiter die alte Sicht. Prüfen mit `curl -s http://127.0.0.1:8000/api/health` (`developer_mode`). Nur `true`, `1`, `yes`, `on` schalten die Entwicklersicht ein; Tippfehler ergeben still die Nutzersicht.
19. Tests, die `method` oder `search_method` frei wählen, brauchen `Settings(developer_mode=True)`; ohne den Schalter erzwingt die Route `llm` bzw. `hybrid`. Die Sichten und Fallbacks sind in `tests/test_view_modes.py` abgedeckt.

**Bekannte Grenzen (ehrlich benannt)**

- Die Trefferqualität des neuen Systems ist **nicht evaluiert** (die frühere Evaluation und Ground Truth wurden entfernt). Rang ist keine Qualitätsaussage.
- Das Lexikon (23 Konzepte) ist handgeschrieben und unvollständig. Ohne Key hängt die Suchqualität stark davon ab.
- Abdeckung je Informationsbedarf ist ein **Textindiz** (BM25 ≥ 50 % des besten oder Semantik-Top-3).
- Datensatzkürzel in der Frage werden nur bei exaktem Wortgrenzen-Treffer erkannt.
- `/api/search` ist implementiert und getestet, wird vom Frontend aber nicht genutzt. `/api/profile/refresh` ebenfalls nicht.
- Mehrere gleichzeitige Nutzer sind nicht vorgesehen (lokaler Prototyp, keine Nutzerverwaltung).
- Der Embedding-Cache liegt unverschlüsselt im Dateisystem. Er enthält nur Vektoren aus Katalogtexten.

---

## 8. Wie man die Anwendung testet und ändert

**Befehle**

```bash
.venv/bin/python -m pytest tests -q                         # alle Tests
.venv/bin/python -m pytest tests/test_backend_search.py::test_name -q   # ein Test
.venv/bin/python -m backend                                 # Server (http://127.0.0.1:8000)
curl -s http://127.0.0.1:8000/api/health                    # Lebenszeichen
```

**Test-Injektion statt echter API:** `build_services(analyzer_backend=…, embedder=…, use_openai=False)` ([`backend/container.py`](../backend/container.py)) erlaubt Fakes für LLM und Embeddings. So lassen sich alle Fehlerpfade ohne Netz und ohne Key testen (siehe `tests/test_backend_*.py`).

**Ohne Key lokal demonstrieren:** Einfach starten. Die Regelanalyse und BM25 reichen für alle Schritte. **Mit Key:** `.env` aus `.env.example` anlegen und `OPENAI_API_KEY` eintragen. **Verfahren gezielt testen:** `DEVELOPER_MODE=true` setzen (in `.env` oder `DEVELOPER_MODE=true .venv/bin/python -m backend`), dann erscheinen die Auswahlen für Analyse und Suche.

**Wo ändere ich was?**

| Ziel | Datei |
|---|---|
| LLM-Prompt oder -Schema | `backend/services/research_analyzer.py` (Prompt), `backend/models/llm_schema.py` (Schema; Schema schlank halten, kein `default`/Constraints wegen Strict Mode) |
| Neue Prüfung oder Statusregel | `backend/services/metadata_checks.py` + Wortlaut-Tests |
| Suchgewichtung, Fusion | `backend/services/dataset_search.py` (Konstanten `RRF_K`, `SEMANTIC_TOP`, `KEYWORD_TOP`, `COVER_*`) |
| Verknüpfungslogik | `backend/services/compatibility_engine.py` |
| Auswahl der Hauptempfehlung und Alternativen | `backend/services/recommendation.py` (Sortierschlüssel `key` in `_combinations`, Dominanzfilter `_strictly_dominates`) |
| Fachbegriffe (de → en) | `backend/core/lexicon.py` (nicht auf Testergebnisse nachjustieren) |
| Sicht (Nutzer/Entwickler), Erzwingen von `llm`/`hybrid` | `backend/config.py` (`developer_mode`), `backend/api/routes.py` (`_analysis_method`, `_options`), `frontend/js/main.js` (`state.developer`), `frontend/js/views.js` (Auswahlen) |
| Neue Ansicht/Text | `frontend/js/views.js`, Bausteine in `frontend/js/ui.js` |
| Neues Feld im Profil | `backend/models/requirements.py` und `llm_schema.py`, `research_analyzer.py`, `views.js` |

**Vor dem Abschluss einer Änderung:** Tests ausführen, bei Backend-Änderungen den Server starten und `/api/health` prüfen, bei Frontend-Änderungen einen Durchlauf im Browser (Konsole auf CSP-Fehler prüfen), bei neuen Abhängigkeiten Pflege und Schwachstellen prüfen (`security.md`).
