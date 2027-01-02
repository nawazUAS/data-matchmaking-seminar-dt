# Data-Matchmaking

Seminarprojekt Frankfurt UAS, Gruppe 6. Die Anwendung führt Forschende in Economics und Finance von einer **Forschungsfrage** zu **geeigneten Datensätzen** des Bundesbank-Forschungsdatenkatalogs und zu einer **begründeten Hauptempfehlung für eine gemeinsame Datengrundlage** (2 bis 3 Datensätze, dokumentiert verknüpfbar) mit Alternativen und transparent ausgewiesenem Bedarfsabdeckungsstatus.

Das System ist eine **Entscheidungsunterstützung auf Basis von Katalog-Metadaten**. Es gibt keinen Gesamtscore und keine „beste Kombination“; die Auswahl der Datengrundlage trifft der Forschende.

## Workflow

1. **Frage**: „Was möchtest du erforschen?“ – Forschungsfrage in natürlicher Sprache.
2. **Datenbedarf**: Die Ableitung erfolgt automatisch per LLM (mit Streaming) und fällt ohne Key oder bei Fehlern auf die Regelanalyse zurück (in der Entwicklersicht wählbar, s. u.). Das Profil enthält Forschungsgegenstand, benötigte Informationen, Zeitraum und geografische Abdeckung; alle Angaben sind editierbar und keine blockiert die Suche. Fehlendes wird als gezielte Rückfrage (höchstens drei) angeboten.
3. **Datensätze**: Hybride Suche (BM25 + Embeddings, ohne Embeddings automatisch nur BM25; in der Entwicklersicht wählbar: BM25, Embedding oder Kombiniert) mit Begründung, Zeitraum, Identifikatoren, Zugang und Prüfstatus je Datensatz.
4. **Verknüpfungen**: Direkte und indirekte Verknüpfungspfade (inklusive mehrstufiger Ketten) der vorgeschlagenen Datengrundlagen mit Graphdarstellung, zeitlichen und strukturellen Einschränkungen.
5. **Empfehlung**: Überschaubare Vorschläge mit Begründung, Einschränkungen und offenen Informationen; weitere relevante Datensätze ohne dokumentierte Verknüpfung bleiben sichtbar (nicht ausgeschlossen).

Änderungen im Datenbedarf lassen sich jederzeit vornehmen; die Suche wird dann erneut ausgeführt.

## Installation und Start

Voraussetzung: Python ≥ 3.11.

```bash
python3.13 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt     # nur Laufzeit: requirements.txt
cp .env.example .env                                 # optional: OPENAI_API_KEY eintragen
.venv/bin/python -m backend                          # http://127.0.0.1:8000
```

Der Server bindet ausschließlich an `127.0.0.1` (Port über `PORT` änderbar). `requirements.lock.txt` enthält den vollständigen, auf Schwachstellen geprüften Stand aller Pakete.

### OpenAI-API konfigurieren

| Variable | Bedeutung | Standard |
|---|---|---|
| `OPENAI_API_KEY` | Key für Forschungsfragenanalyse und Embeddings | – (nicht gesetzt) |
| `OPENAI_MODEL` | Modell für die Analyse (Structured Outputs) | `gpt-4.1-mini` |
| `OPENAI_EMBEDDING_MODEL` | Embedding-Modell | `text-embedding-3-small` |
| `DEVELOPER_MODE` | `true` = Entwicklersicht (Analyse- und Suchverfahren manuell wählbar, zum gezielten Testen); sonst Nutzersicht | `false` |

Der Key wird nur serverseitig aus der Umgebung oder der lokalen `.env` gelesen (`backend/config.py`). Er wird nie an das Frontend ausgeliefert, nie geloggt und `.env` steht in der `.gitignore`. Umgebungsvariablen haben Vorrang vor der `.env`; ein Inline-Kommentar hinter dem Wert (`DEVELOPER_MODE=true  # …`) ist erlaubt.

**Ohne Key** funktioniert die Anwendung mit definiertem Fallback: regelbasierte Analyse (`backend/core/question_analysis.py`) und reine BM25-Suche. Die Oberfläche weist darauf in den Hinweisen (`notices`) der Analyse bzw. Suche hin. Fällt die API zur Laufzeit aus, greift derselbe Fallback; Fehlerdetails werden nicht an den Nutzer weitergegeben.

### Nutzersicht und Entwicklersicht

| | Nutzersicht (Standard) | Entwicklersicht |
|---|---|---|
| Aktivierung | `DEVELOPER_MODE` nicht gesetzt oder `false` | `DEVELOPER_MODE=true` (auch `1`, `yes`, `on`) |
| Oberfläche | keine technischen Auswahlen | Auswahl „Methode zur Ableitung“ (Regelbasiert / LLM-basiert) und „Suchverfahren“ (BM25 / Embedding / Kombiniert); Anzeige des genutzten Suchmodus |
| Anforderungsanalyse | immer LLM; ohne Key oder bei Fehler automatisch Regelanalyse | frei wählbar |
| Datensatzsuche | immer hybrid (BM25 + Embeddings); ohne Embeddings automatisch BM25 | frei wählbar |

Die Entscheidung fällt vollständig im Backend: In der Nutzersicht ignoriert der Server `method` und `options.search_method` der Anfrage (`backend/api/routes.py`). Das Frontend liest nur `developer_mode` aus `GET /api/health`; zum Umschalten ist keine Frontend-Änderung nötig, aber ein Neustart des Servers (auf Vercel: Environment Variable setzen und neu deployen). Beide Sichten nutzen dieselbe Analyse-, Such-, Fallback- und Empfehlungslogik und liefern bei gleichem Verfahren dieselben Ergebnisse.

An OpenAI werden gesendet: die Forschungsfrage (Analyse), der abgeleitete Anforderungstext (Embedding der Suchanfrage) und die Katalogtexte (Name, Kategorie, Teilbestände) einmalig für die Dataset-Vektoren (lokal in `.cache/` zwischengespeichert).

### Expertentest (DEV und FINAL)

Zwei getrennte Modi, nur per Umgebung/`.env` schaltbar (Neustart nötig, nie per Frontend). Beide gleichzeitig aktiv ergeben eine Konfigurationsfehlermeldung beim Start; beide aus = die Anwendung verhält sich unverändert (keine DB, keine `/api/expert`-Routen). Es gibt keine zweite Anwendung: DEV und FINAL nutzen den bestehenden Workflow und dieselbe Oberfläche.

- **`EXPERT_TEST_MODE_DEV`** (Administratoren): Einer der zehn Fälle aus `data/expert_test_cases.json` wird mit dem echten Workflow (LLM, Suche, Kombination) durchlaufen und vollständig aufgezeichnet (Forschungsfrage, Ableitung, Konkretisierung, Datensatzsuche, Kombination, Ergebnis; jeder Schritt sofort nach Abschluss gespeichert). Derselbe Fall ist beliebig oft spielbar, jeder Durchlauf hat eine eigene Run-ID; ältere Entwürfe werden nie überschrieben. Im Administrator-Bereich gibt es je Durchlauf eine Detailansicht mit JSON-Download und die Aktionen „Für FINAL-Modus freigeben“ oder „Verwerfen“. Freigegebene Durchläufe sind unveränderlich, unvollständige nicht freigebbar. Dort wird auch die FINAL-Evaluationsversion zusammengestellt (Fälle wählen, je Fall einen freigegebenen Run bestimmen, Reihenfolge, Fälle ausschließen, prüfen) und mit „FINAL-Evaluationsversion veröffentlichen“ als unveränderliche Version erzeugt (`data/expert_final/final_vNNN.json`, zusätzlich unveränderlich in der DB).
- **`EXPERT_TEST_MODE_FINAL`** (Experten): Spielt die freigegebenen DEV-Aufzeichnungen der veröffentlichten Version als „standardisierte Simulation“ ab. Es läuft kein LLM, kein Embedding, keine Suche und keine Kombination; alle Experten sehen identische Ergebnisse, die Stream-Vorschau wird als Replay wiedergegeben. Danach folgt Schritt „07 – Fachliche Bewertung“ (Fragebogen Version 1, unverändert). Der Workflow ist für Experten schreibgeschützt. Sessions sind unterbrech- und fortsetzbar, Antwort-Entwürfe werden gespeichert; laufende Sessions bleiben auf ihrer FINAL-Version. Ohne veröffentlichte Version antwortet der Start mit 409; die Version muss zuvor im DEV-Modus veröffentlicht werden.

| Variable | Bedeutung | Standard |
|---|---|---|
| `EXPERT_TEST_MODE_DEV` | `true` schaltet den DEV-Modus ein (benötigt `EXPERT_TEST_ADMIN_TOKEN`) | `false` |
| `EXPERT_TEST_MODE_FINAL` | `true` schaltet den FINAL-Modus ein | `false` |
| `EXPERT_TEST_ADMIN_TOKEN` | Administrator-Token (mindestens 16 Zeichen), nur im Header `X-Admin-Token`, nie per Query | – |
| `EXPERT_TEST_DB_PATH` | SQLite-Datei für Sessions, Aufzeichnungen, FINAL-Versionen und Bewertungen | `var/expert_test.sqlite3` |
| `EXPERT_TEST_FINAL_DIR` | Verzeichnis der veröffentlichten FINAL-Versionsdateien | `data/expert_final/` |
| `EXPERT_TEST_BLOB` | `true` sichert die SQLite-Datei nach jeder Bewertung in Vercel Blob (Erweiterungen wie Retry und Sync-Status sind zurückgestellt) | `false` |
| `EXPERT_TEST_BLOB_ACCESS` | `private` oder `public`; muss zum Zugriffsmodus des Blob-Stores passen | `private` |

Die frühere Einzelvariable `EXPERT_TEST_MODE` wird nicht mehr ausgewertet (nur eine Log-Warnung).

Die Experten-Session hängt an einem HttpOnly-Cookie (`SameSite=Strict`), in der Datenbank steht nur dessen Hash. Gesichert werden Experten-ID, Session-ID, FINAL-Version, aktueller Fall, Status je Fall, abgespielte Schritte, Antworten (auch Entwürfe) und Zeitstempel. Nach einem Neuladen wird der Stand wiederhergestellt. Oben rechts setzt „↺ Zurücksetzen“ den Durchlauf zurück; die verworfene Session bleibt mit Status `reset` in Datenbank und Export (Spalte `session_status`).

Der Administrator-Bereich liegt im DEV-Modus außerhalb einer Aufzeichnung, im FINAL-Modus unter `#admin`; das Token bleibt nur im Speicher des Browsers. Fall-IDs (`GT_…`) und Run-IDs erscheinen nie im Experten-Frontend, nur im Admin-Bereich und im Export (Teilnehmer-ID, Session-ID, Fall-ID, DEV-Run-ID, FINAL-Version, Zwischenergebnisse, Empfehlung, Antworten, Freitext, Zeitstempel/Status):

```bash
curl -H "X-Admin-Token: $EXPERT_TEST_ADMIN_TOKEN" "http://127.0.0.1:8000/api/expert/admin/export?format=json"   # oder format=csv
```

**Vercel Blob:** Mit `EXPERT_TEST_BLOB=true` wird nach jeder abgeschickten Bewertung (und nach „Zurücksetzen“) ein konsistentes Abbild der SQLite-Datei unter `expert-test/expert_test.sqlite3` im Blob-Store überschrieben; Fehler werden nur geloggt und brechen den Test nie ab. Fehlt die lokale Datei beim Start (auf Vercel liegt sie unter `/tmp` und ist flüchtig), wird das letzte Abbild zurückgespielt. Zugangsdaten liefert Vercel (`BLOB_READ_WRITE_TOKEN` bzw. OIDC, wenn der Store mit dem Projekt verbunden ist), nie der Code. Der Zugriffsmodus wird beim Anlegen des Stores festgelegt: Die Antworten der Experten gehören in einen **privaten** Store (Standard `EXPERT_TEST_BLOB_ACCESS=private`); bei einem öffentlichen Store wären sie über die Blob-URL ohne Anmeldung abrufbar. Grenze: Laufen mehrere Vercel-Instanzen parallel, hat jede ihre eigene SQLite-Datei und das letzte Abbild überschreibt die anderen; für den Test daher ein Deployment mit einer Instanz nutzen oder lokal testen.

## Tests

```bash
.venv/bin/python -m pytest tests -q                                              # alle Tests (kein Netzwerk, kein API-Key nötig)
.venv/bin/python -m pytest tests/test_backend_search.py -q                       # eine Datei
.venv/bin/python -m pytest tests/test_backend_search.py::test_fusion_ranks_items_found_by_both_methods_first -q   # ein Test
```

OpenAI wird in Tests durch Fakes ersetzt. Die Tests lesen `data/` nur lesend. Beide Sichten und die automatischen Fallbacks (LLM → Regeln, hybrid → BM25) decken `tests/test_view_modes.py` ab; Tests mit freier Verfahrenswahl setzen `Settings(developer_mode=True)`.

## Architektur (Kurzfassung)

```
frontend/               HTML, CSS, Vanilla-JS (ES-Module, keine Build-Pipeline, kein Inline-Code wegen CSP)
backend/
  main.py, __main__.py  FastAPI-App, Security-Header, Start (127.0.0.1)
  api/                  Routen und Schemas (nur Validierung und Weiterleitung)
  models/               Pydantic: Anforderungsprofil, LLM-Schema, Optionen, Ergebnisse
  services/
    research_analyzer.py   Forschungsfrage -> Profil (OpenAI Structured Outputs, Regel-Fallback)
    embeddings.py          Embedding-Index mit lokalem Cache und Backoff
    dataset_search.py      BM25 + Embeddings, Fusion (RRF), strukturierte Filter, Begründungen
    metadata_checks.py     Zeit, Frequenz, Einheit, Raum: deterministische Prüfungen
    compatibility_engine.py  NetworkX-Graph, direkte/indirekte Pfade, Join-Plan
    recommendation.py      Hauptempfehlung, Alternativen und Einzeldatensätze (Relevanz, Eignung, Kombinierbarkeit getrennt)
    data_reports.py        Löst die Katalog-URL zur Laufzeit auf das neueste Data-Report-PDF auf (nur www.bundesbank.de, Cache, Fallback: Datensatz-Seite)
  container.py, config.py  Verdrahtung und Konfiguration
  core/                  Katalog-Loader, BM25, Lexikon, regelbasierte Analyse (Fallback ohne OpenAI)
tests/                  pytest
data/                   datasets.json, mapping.json (nicht verändern)
docs/                   ARCHITEKTUR.md, KI_ANWENDUNGSVERSTAENDNIS.md, KONZEPT.md, 01–03 (Pipeline: Anforderungen, Suche, Kombination/Empfehlung)
context/                Gesprächs- und Interviewdokumentation
```

Details: [`docs/ARCHITEKTUR.md`](docs/ARCHITEKTUR.md). Ausführliches Anwendungsverständnis (Komponenten, Nutzerverlauf, Edge Cases): [`docs/KI_ANWENDUNGSVERSTAENDNIS.md`](docs/KI_ANWENDUNGSVERSTAENDNIS.md). Fachliche Herkunft der Entscheidungen: [`docs/KONZEPT.md`](docs/KONZEPT.md). Pipeline im Detail: [`01`](docs/01_DATENANFORDERUNGEN_ABLEITEN.md), [`02`](docs/02_DATENSATZSUCHE_EINZELN.md), [`03`](docs/03_DATENSATZKOMBINATIONEN_UND_EMPFEHLUNG.md).

## Wichtige Einschränkungen

- **Nur Metadaten.** Es werden keine Rohdaten verknüpft und keine Match Rates, Overlaps oder Missing-Value-Raten berechnet; sie sind immer „nicht geprüft“.
- „Keine dokumentierte Verknüpfungsmöglichkeit anhand der Metadaten erkannt“ heißt **nicht** „nicht kombinierbar“. Sechs Datensätze haben im Katalog keine Identifikatoren.
- Fehlendes `end_year` bedeutet „Ende nicht dokumentiert“, nicht „laufend“. Die Laufend-Annahme ist eine abschaltbare, ausgewiesene Nutzerannahme.
- Eine Kante in `mapping.json` belegt nur, dass eine Mapping-Tabelle existiert, nicht deren Qualität. Längere Ketten sind nicht unmöglich, aber mit mehr Unsicherheit verbunden.
- Der Katalog enthält kein Variablenverzeichnis, keine Beobachtungseinheit und keine räumliche Abdeckung. Die Einheit wird nur heuristisch aus `category` abgeleitet; Variablen- und Raumverfügbarkeit sind „unbekannt“.
- `BISTA-DOM` und `BISTA-MOF` sind anhand der Metadaten kaum unterscheidbar und werden nicht miteinander kombiniert.
- Das System wurde nicht gegen eine Referenz evaluiert; die Trefferqualität ist nicht geprüft.

## Datenschutz

Die Gesprächsdokumentation in `context/` enthält Bundesbank-Interna und dürfen nicht außerhalb des Projekts weitergegeben werden. An OpenAI gehen nur Forschungsfrage, abgeleitete Anforderungen und Katalogtexte und keine Gesprächsinhalte. Secrets gehören nie ins Repository.
