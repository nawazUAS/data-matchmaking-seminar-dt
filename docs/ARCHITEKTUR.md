# Architektur des Data-Matchmaking-Prototyps

Stand: 27.12.2026. Dieses Dokument gibt den **Gesamtüberblick** über Frontend, FastAPI-Backend, hybride Suche, NetworkX-Kombinationserkennung und Empfehlungslogik. Die Details der drei Pipeline-Schritte stehen in:

| Schritt | Dokument | Inhalt |
|---|---|---|
| 1 | [`01_DATENANFORDERUNGEN_ABLEITEN.md`](01_DATENANFORDERUNGEN_ABLEITEN.md) | Forschungsfrage → `RequirementProfile` (LLM oder Regeln, Streaming, Bereinigung, Rückfragen) |
| 2 | [`02_DATENSATZSUCHE_EINZELN.md`](02_DATENSATZSUCHE_EINZELN.md) | Filter, BM25, Embeddings, RRF, Bedarfsabdeckung, Metadatenprüfungen, Einzelempfehlung |
| 3 | [`03_DATENSATZKOMBINATIONEN_UND_EMPFEHLUNG.md`](03_DATENSATZKOMBINATIONEN_UND_EMPFEHLUNG.md) | Graphmodell, Kandidaten, Dominanz, Ranking, Regelmatrix |

Fachliche Herkunft der Entscheidungen: [`KONZEPT.md`](KONZEPT.md). Verhalten aus Nutzersicht, Edge Cases und Fallstricke: [`KI_ANWENDUNGSVERSTAENDNIS.md`](KI_ANWENDUNGSVERSTAENDNIS.md).

## 1. Leitprinzipien

1. **LLM und deterministische Logik getrennt.** Das LLM interpretiert nur die Forschungsfrage. Suche, Verknüpfungspfade, Prüfungen und Empfehlung laufen in Python auf dem Katalog. Das LLM-Schema (`backend/models/llm_schema.py`) hat kein Feld für Datensätze, Identifikatoren oder Mappings; ein Test erzwingt das.
2. **Zwei Sichten, ein Backend.** Der Schalter `DEVELOPER_MODE` (`Settings.developer_mode`, Standard aus) entscheidet, wer das Verfahren wählt. **Nutzersicht:** Das Backend wählt allein (`_analysis_method` und `_options` in `backend/api/routes.py` erzwingen `llm` bzw. `hybrid`, Client-Wünsche werden ignoriert); Fallbacks sind automatisch und ausgewiesen: ohne Key oder bei Fehler Regelanalyse, ohne Embeddings BM25. **Entwicklersicht:** Ableitung `AnalyzeRequest.method` (`llm` | `rules`; `rules` ruft nie OpenAI auf) und Suche `RecommendOptions.search_method` (`bm25` | `embedding` | `hybrid`) bleiben frei wählbar. Eine ausdrücklich gewählte Embedding-Suche wechselt bei fehlendem Key oder API-Fehler nie still auf BM25, sondern liefert leere Treffer mit Hinweis. Beide Sichten nutzen dieselbe Analyse-, Such- und Fallback-Logik (`ResearchAnalyzer`, `DatasetSearch`); das Frontend liest die Sicht nur aus `GET /api/health` (`developer_mode`).
3. **Keine Scheinsicherheit.** Jede Prüfung hat einen von fünf Status (`ok`, `limited`, `conflict`, `unknown`, `not_evaluated`). Empirische Größen (Match Rate, Join-Verlust, Überschneidung) sind immer „nicht geprüft“.
4. **Kein Gesamtscore.** Der Suchrang ist reine Reihenfolge, der RRF-Wert wird nie ausgegeben. Die Hauptempfehlung entsteht aus einem lexikographischen Sortierschlüssel (Abschnitt 6), nicht aus einem gewichteten Score, und ist ein begründeter Vorschlag, keine „beste Lösung“.
5. **Relevanz, Eignung und Kombinierbarkeit bleiben getrennt.** Die Mapping-Struktur beeinflusst weder Suchrang noch Trefferauswahl.
6. **Nutzer entscheidet.** Das Profil ist vollständig editierbar, Annahmen sind abschaltbar und werden ausgewiesen.

## 2. Ablauf

```mermaid
flowchart LR
    Q[Forschungsfrage] --> A[research_analyzer<br/>Nutzersicht: llm mit Regel-Fallback<br/>Entwicklersicht: llm oder rules]
    A --> P[RequirementProfile<br/>editierbar, mit Herkunft]
    P --> S[dataset_search<br/>Filter, BM25, Embeddings, RRF<br/>Nutzersicht: hybrid mit BM25-Fallback]
    S --> M[metadata_checks<br/>Zeit, Frequenz, Einheit, ...]
    S --> C[compatibility_engine<br/>NetworkX]
    M --> R[recommendation<br/>Einzel und Kombination]
    C --> R
    R --> UI[Frontend: 5 Ansichten]
    P -. Änderung im Browser .-> S
```

Der Server ist zustandslos: Das Frontend hält Frage, Profil und Ergebnis im Speicher und sendet bei jeder Anfrage das komplette Profil mit. Das Profil wird bei **jeder** Anfrage neu validiert (Vertrauensgrenze).

## 3. Komponenten

| Komponente | Datei | Aufgabe |
|---|---|---|
| Anforderungsmodell | `backend/models/requirements.py` | `RequirementProfile` mit `origin` (explicit/inferred/user/unknown), `confidence`, Rollen je Informationsbedarf, Rückfragen (`QUESTION_PRIORITY`, höchstens `MAX_OPEN_QUESTIONS` = 3) |
| LLM-Schema | `backend/models/llm_schema.py` | Spiegel des Profils für OpenAI Strict Mode (keine Defaults/Constraints); neue Profilfelder immer in beiden Dateien |
| Forschungsfragenanalyse | `backend/services/research_analyzer.py` | `OpenAIAnalyzer` (Structured Outputs, optional gestreamt), `profile_from_llm` (Bereinigung), `preview_from_snapshot` (Vorschau), `profile_from_rules` (Fallback, Details in Schritt 1) |
| Regelanalyse | `backend/core/question_analysis.py`, `backend/core/lexicon.py` | Tokenisierung, Konzeptlexikon (23 Konzepte, deutsch → englische Katalogbegriffe), Trigger für Einheit, Frequenz, Region, Zeitraum |
| Katalog | `backend/core/catalog.py` | Laden und Validieren von `datasets.json` und `mapping.json`; `TimeSpan` mit `end_status`; ungerichteter `IdentifierGraph`; `CatalogError` bei Fehlern (Start bricht ab) |
| BM25 | `backend/core/search.py` | Eigene Okapi-BM25-Implementierung (`rank-bm25` bewusst nicht genutzt) |
| Embeddings | `backend/services/embeddings.py` | Katalogvektoren einmalig, JSON-Cache `.cache/dataset_embeddings.json` (SHA-256 aus Modell und Text); 60 s Backoff nach Fehlern |
| Hybride Suche | `backend/services/dataset_search.py` | Filter → BM25 (Top 15) und Semantik (Top 10) → RRF (k = 60) → `DatasetCard` mit Begründung, Prüfungen, Bedarfsabdeckung, Rollenhinweisen |
| Metadatenprüfungen | `backend/services/metadata_checks.py` | Zeit (Jahresebene, mit Unterscheidung verbunden/unverbunden), Frequenz, Einheit (Heuristik aus `category`), Raum, Variablen, Identifikatoren |
| Kompatibilitätsengine | `backend/services/compatibility_engine.py` | Graph, direkte/indirekte Pfade, Paarprüfungen, Join-Plan (Spannbaum), Graph-Teilansicht, `LABEL_*` |
| Empfehlung (aktiv) | `backend/services/recommendation.py` | Kandidaten (Einzel und Kombination), Dominanzfilter, Ranking, `primary_recommendation`, `alternatives`, `further_datasets` |
| Empfehlung (Fallback) | `backend/core/recommendation.py` | Nur `find_indistinguishable` (Zwillingserkennung) wird vom aktiven Service genutzt; `core/` importiert nie aus `services/` oder `api/` |
| Data Reports | `backend/services/data_reports.py` | Neuestes Data-Report-PDF eines Datensatzes aus der Katalog-`url` (nur `www.bundesbank.de`, HTTPS, Timeout, Cache); Route `GET /api/data-report/{abbreviation}` |
| Ergebnismodelle | `backend/models/results.py` | `Status`, `Check`, `DatasetCard`, `Combination`, `SuitabilitySummary`, `CompatibilitySummary`, `RecommendationResponse` |
| Optionen | `backend/models/options.py` | `SearchFilters`, `RecommendOptions` (`search_method`, `top_datasets`, `max_combinations`, `max_alternatives`, `min_set_size`, `max_set_size`) |
| API | `backend/api/routes.py`, `backend/api/schemas.py` | Dünne Routen, Validierung, Weiterleitung; in der Nutzersicht Erzwingen von `llm`/`hybrid` (`_analysis_method`, `_options`) |
| Verdrahtung | `backend/container.py`, `backend/config.py` | `build_services(...)` (Test-Injektion), Einstellungen aus Umgebung/`.env` (u. a. `OPENAI_API_KEY`, `DEVELOPER_MODE`; Inline-Kommentare ` # …` in der `.env` werden abgeschnitten) |
| Frontend | `frontend/` | Fünf Ansichten, SVG-Graph, kein Framework, kein Build; Verfahrensauswahl (Ableitung, Suche) und Anzeige des Suchmodus nur bei `developer_mode` |

### API

| Route | Zweck |
|---|---|
| `GET /api/health` | Status, `developer_mode`, `llm_configured`, `semantic_search_configured`, Zahl Datensätze/Mapping-Paare (nie der Key) |
| `GET /api/catalog/options` | Kategorien, Periodizitäten, Identifikatoren |
| `POST /api/analyze` | Frage → Profil (`method`: `llm` \| `rules`; nur in der Entwicklersicht wirksam, sonst immer `llm` mit Regel-Fallback) |
| `POST /api/analyze/stream` | Wie oben als NDJSON: `preview` (nur Anzeige), genau ein `final` (Profil) oder `error` |
| `POST /api/profile/refresh` | Rückfragen neu berechnen (kein LLM-Aufruf; vom Frontend aktuell nicht genutzt) |
| `POST /api/search` | Nur Datensatzsuche (vom Frontend aktuell nicht genutzt) |
| `POST /api/recommend` | Suche + Empfehlung: `primary_recommendation`, `alternatives`, `combinations` (= beide verkettet), `further_datasets`, `datasets`, `excluded`, `caveats`, `unknowns`, `notices` (`options.search_method` nur in der Entwicklersicht wirksam, sonst immer `hybrid` mit BM25-Fallback) |
| `GET /api/data-report/{abbreviation}` | Weiterleitung auf das neueste Data-Report-PDF (zur Laufzeit aus der Katalog-`url` aufgelöst, nur `www.bundesbank.de`, Cache, Fallback: Datensatz-Seite) |

## 4. Hybride Suche (Kurzfassung, Details in Schritt 2)

- **BM25** über Name, Kürzel, Kategorie und Teilbestände. Suchbegriffe: LLM-/Nutzerbegriffe, Synonyme, Informationsbedarfe, Konzeptlexikon, Einheiten, ausdrücklich genannte Datensatzkürzel. Jahreszahlen und Füllwörter sind keine Suchbegriffe. Die Priorität der Anforderungen (Schritt 1) ordnet die Anfrage: zwingende Begriffe bilden den Kern, gewünschte erweitern, optionale ergänzen nur und sind gedeckelt (`MAX_OPTIONAL_TERMS`); BM25 selbst bleibt unverändert, es gibt keine Gewichtung.
- **Embeddings** (OpenAI, Kosinus-Ähnlichkeit) über Katalogtexte und den Anforderungstext. Ein einziger API-Aufruf bedient die Gesamtanfrage und bis zu 6 Anfragen je Informationsbedarf.
- **Fusion**: RRF `Σ 1/(60 + Rang)`, nur zur Sortierung; Gleichstand alphabetisch nach Kürzel.
- **Filter** (Zeitraum, Periodizität, Identifikatoren, Kategorie) laufen vor der Suche; Ausschlüsse werden mit Grund aufgelistet. Ein unbekanntes Ende schließt nie aus. Der Zeitraum schließt nur aus, wenn er zwingend (`mandatory`) ist; nicht zwingende Anforderungen lösen nie ein K.-o. aus. Die Bedarfsabdeckung weist je Bedarf die Priorität aus (`DatasetCard.covers_priorities`), bleibt aber ein Textindiz und kein Beleg für Variablen.
- **Modus** im Ergebnis: `hybrid`, `keywords_only` oder `semantic_only`. `hybrid` ohne Key fällt ausgewiesen auf BM25 zurück; `embedding` ohne Key liefert leere Treffer mit Hinweis.
- **Erweiterbarkeit**: Die Suche greift über `Catalog`/`Dataset` zu. Weitere Kataloge (Destatis, Eurostat, IAB) ließen sich über einen zusätzlichen Loader mit denselben Feldern anbinden.

## 5. NetworkX-Modell (Kurzfassung, Details in Schritt 3)

Ungerichteter Graph mit zwei Knotenarten und zwei Kantenarten. Er ist **nicht bipartit**, weil Identifikatoren untereinander über Mapping-Kanten verbunden sind:

- Knoten `ds:<Kürzel>` (Datensatz) und `id:<Name>` (Identifikator);
- Kante `uses`: Datensatz ↔ Identifikator (aus `datasets.json`);
- Kante `mapping`: Identifikator ↔ Identifikator (aus `mapping.json`, beide Richtungen).

Pfadsuche je Datensatzpaar (`CompatibilityEngine.link`):

1. **Direkt** (`direct`, 0 Schritte): gemeinsamer Identifikator. Fehlt eine gemeinsame Form (anonymisiert/original), steht ein Hinweis in den Notizen.
2. **Indirekt** (`indirect`, ≥ 1 Schritt): kürzeste Pfade im reinen Mapping-Teilgraphen (`all_shortest_paths`, höchstens 3 angezeigt). Ab 2 Schritten Hinweis auf möglichen Informationsverlust (GES-002, nicht quantifizierbar).
3. **Keine erkannt** (`none`): Datensatz ohne Identifikator oder kein Pfad im Mapping. Formulierung immer „keine dokumentierte Verknüpfung erkannt“ (`LABEL_NONE`), nie „nicht kombinierbar“. Identifikatoren ohne Mapping-Eintrag (`ISIN`, `SYSNR`, `PATSTAT_CD`) werden genannt.

Verteilung der 561 Datensatzpaare im aktuellen Katalog (per Lauf belegt): 99 direkt, 99 über 1 Mapping-Schritt, 132 über 2 Schritte, 231 ohne dokumentierte Verknüpfung.

Auf Mengenebene bestimmt ein minimaler Spannbaum den Join-Plan (`join_plan`); die Zusammenhangskomponenten entscheiden, ob eine Menge als verbunden gilt (`len(comps) == 1`).

## 6. Empfehlung (Kurzfassung, Details in Schritt 3)

**Trennung der drei Fragen** (je eigene Komponente):

| Frage | Komponente | Ausgabe |
|---|---|---|
| Relevanz: Passt der Datensatz zur Forschungsfrage? | `dataset_search` | Suchrang, Bedarfsabdeckung (Textindiz) |
| Eignung: Passen Zeit, Frequenz, Einheit? | `metadata_checks` | Status je Datensatz (`SuitabilitySummary`) |
| Kombinierbarkeit: Gibt es eine dokumentierte Verknüpfung? | `compatibility_engine` | `direct` / `indirect` / `none` (`CompatibilitySummary`) |

**Kandidaten** sind Einzeldatensätze (`recommendation_type="single"`) und Mengen aus 2 bis `max_set_size` Datensätzen (Standard `min_set_size` 1, `max_set_size` 3, Bereich bis 5). Ausgeschlossen werden Zwillingspaare (`BAKIS-M/BAKIS-W`, `BISTA-DOM/BISTA-MOF`, `SITS/SIFCT`) und Kandidaten mit dokumentiertem Zeitwiderspruch (`Status.CONFLICT`).

- **Verbundene Mengen** (eine Zusammenhangskomponente): brauchen einen gemeinsamen Zeitraum, sonst `CONFLICT`.
- **Unverbundene Mengen** (`kind="none"`): nur zulässig bei komplementären Rollen (`dependent` + `explanatory`) oder bei komplementären und unterscheidbaren Bedarfsabdeckungen. Fehlende Zeitüberschneidung ist dort kein K.-o., sondern `LIMITED` bzw. `UNKNOWN` (getrennte/vergleichende Nutzung).

**Ranking** (lexikographisch, kleinere Werte gewinnen, kein gewichteter Score):

1. Zahl abgedeckter Informationsbedarfe (mehr zuerst)
2. fachliche Komplementarität (Rollen vor Kategorien)
3. Zeitstatus (`ok` < `limited` < `unknown`)
4. Kompatibilitätsordnung: Einzeldatensatz (0,0) < direkt (1,0) < indirekt (2, Schritte) < unverbunden (3,0)
5. Mengengröße (kleiner zuerst, Occam's Razor)
6. Summe der Suchränge (Tie-Breaker)
7. Mitglieder alphabetisch (Tie-Breaker)

**Dominanzfilter** (`_strictly_dominates`): Ein Kandidat entfällt, wenn ein bereits gewählter ihn in Abdeckung, Zeit und Frequenz mindestens gleichwertig abdeckt und sparsamer ist. Bietet der größere Kandidat einen Zeit- oder Frequenzvorteil oder eine dokumentierte Verknüpfung gegenüber einem unverbundenen Kleineren, bleibt er als Alternative erhalten.

**Ausgabe**: `primary_recommendation` (`is_primary=True`) + `alternatives`, insgesamt höchstens `min(max_combinations, 1 + max_alternatives)` (Standard: 6 bei Frontend-Option `max_combinations=6`). `combinations` ist die Verkettung beider (Kompatibilität, UI-Zähler). Treffer, die in keinem Vorschlag stehen, erscheinen in `further_datasets` mit Begründung (nicht ausgeschlossen).

**Expertentest** (optional, höchstens einer von `EXPERT_TEST_MODE_DEV` / `EXPERT_TEST_MODE_FINAL`; beide aus = keine zusätzlichen Routen, keine DB; Details in der README):

| Route | Zweck |
|---|---|
| `/api/analyze/stream`, `/api/recommend` | Unverändert, delegieren in `routes.py` an `expert_routes` (FINAL: Replay einer freigegebenen Aufzeichnung ohne LLM/Suche) bzw. `expert_dev_routes` (DEV: echter Workflow mit Aufzeichnung über die Header `X-Admin-Token` und `X-Expert-Run`); `/api/analyze`, `/api/search` → 403 |
| `/api/expert/*` | FINAL: Session, Fall, Bewertung, Entwurf (`PUT /api/expert/draft`), Reset; Admin: Sessions und Export nur mit `X-Admin-Token` |
| `/api/expert/dev/*` | DEV (nur Admin): Fälle, Durchläufe (Detail, Download, Freigabe, Verwerfen), FINAL-Zusammenstellung, Veröffentlichung, Versions-Download, Export |

Aufzeichnungen (`backend/expert_test/recording.py`) und FINAL-Versionen liegen in SQLite (Trigger machen freigegebene Runs und veröffentlichte Versionen unveränderlich); Versionen zusätzlich als `data/expert_final/final_vNNN.json`, beim FINAL-Start per Hash abgeglichen. Das Experten-Frontend bleibt schreibgeschützt (`state.locked`).

Rollen liegen nur vor, wenn das LLM sie ableiten konnte; ohne LLM zählen alle Bedarfe als zentral. Die Zuordnung Datensatz ↔ Bedarf ist ein Textindiz auf Katalogtexten, keine Variablenprüfung.

## 7. Sicherheit

- Key nur serverseitig (`backend/config.py`, `repr=False`), nie in Antworten, Logs oder Fehlern. `.env*` ist in `.gitignore`.
- Lokaler Start bindet an `127.0.0.1`. Strikte CSP (`default-src 'self'`, keine Inline-Skripte/-Styles, keine CDNs), `nosniff`, `X-Frame-Options: DENY`, `no-referrer`; `/api/*` mit `Cache-Control: no-store`. `/docs`, `/redoc`, `/openapi.json` sind abgeschaltet.
- Eingabevalidierung per Pydantic (Längen, Wertebereiche, Enumerationen); 422-Antworten spiegeln keine Eingaben zurück; unerwartete Fehler liefern eine generische Meldung (Details nur im Server-Log).
- Frontend baut das DOM ausschließlich über `h()`/`s()`/Textknoten (kein `innerHTML`, ein Test prüft das); externe Links nur mit `http(s)` und `rel="noopener noreferrer"`.
- Prompt-Injection: Die Frage steht in `<forschungsfrage>`-Tags, die Ausgabe ist durch das Schema begrenzt und wird bereinigt; das LLM kann keine Verknüpfungen erzeugen.
- Keine Nutzerverwaltung (Prototyp, keine gleichzeitigen Nutzer vorgesehen).
- Expertentest: Admin-Funktionen nur mit `X-Admin-Token` (Header, zeitkonstanter Vergleich, in der DB nur Hashes, im Frontend nur im Speicher); Experten-Sessions per HttpOnly-Cookie; Fall- und Run-IDs erreichen nie das Experten-Frontend.
- `context/` enthält Bundesbank-interne Interviews, steht in `.gitignore` und ist per `.vercelignore` vom Deployment ausgeschlossen.

## 8. Betrieb und Deployment

| Aspekt | Wert |
|---|---|
| Lokal | `.venv/bin/python -m backend` (Python ≥ 3.11, Port über `PORT`, Standard 8000) |
| Tests | `.venv/bin/python -m pytest tests -q` (172 Tests, ohne echte OpenAI-Aufrufe über `FakeBackend`, `FakeEmbedder`, `build_services(use_openai=False)`; Sichten und Fallbacks in `tests/test_view_modes.py`, Tests mit freier Verfahrenswahl nutzen `Settings(developer_mode=True)`) |
| Sicht | `DEVELOPER_MODE=true` in `.env` oder Umgebung (Neustart nötig; auf Vercel als Environment Variable plus neues Deployment). Nicht gesetzt oder `false` = Nutzersicht |
| Vercel | `index.py` re-exportiert `backend.main:app`; `vercel.json` nimmt `backend/`, `data/`, `frontend/`, `images/` ins Function-Bundle auf; `.vercelignore` schließt `context/`, `docs/`, `tests/`, `.bob/`, `.venv/`, `.cache/`, `.env*` aus |
| Ohne Key | Regelanalyse + BM25; alle fünf Ansichten funktionieren, nur gröber (in beiden Sichten; die Hinweise stehen in `notices`) |

Auf einem schreibgeschützten Dateisystem (z. B. Serverless) kann der Embedding-Cache nicht geschrieben werden; das wird abgefangen und nur als Warnung geloggt. Die Vektoren werden dann pro Instanz neu berechnet.

## 9. Grenzen und nächste Schritte

- Variablenverzeichnis, Beobachtungseinheit und räumliche Abdeckung fehlen im Katalog; die Prüfungen bleiben `unknown`.
- Die Qualität der Analyse hängt vom Modell ab; ohne Key ist die Regelanalyse gröber. Das Lexikon ist handgeschrieben und unvollständig.
- Eine systematische Evaluation der Trefferqualität (Recall/Precision gegen eine Referenz) steht aus. Die Tests sichern Logik und Wortlaute ab, nicht die fachliche Trefferqualität.
- Die Bedarfsabdeckung ist ein Textindiz; eine Variablenprüfung ist nicht möglich.
- Keine Parallelisierung der API-Aufrufe; ausreichend für den Prototyp.
