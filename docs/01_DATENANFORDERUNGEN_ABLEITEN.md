# Pipeline-Schritt 1: Ableitung strukturierter Datenanforderungen aus Forschungsfragen

Dieses Dokument beschreibt die fachliche Methodik und die technische Implementierung des **ersten Schritts** der *Data-Matchmaking*-Pipeline: Die automatische Analyse und Transformation unstrukturierter Freitext-Forschungsfragen in ein formal typisiertes, editierbares Anforderungsprofil (`RequirementProfile`).

---

## 0. Sichten (Nutzersicht und Entwicklersicht)

Der Schalter `DEVELOPER_MODE` (Backend, `Settings.developer_mode`, Standard aus) bestimmt, ob `AnalyzeRequest.method` wirksam ist:

| Sicht | Wirksames Verfahren | Auswahl in der Oberfläche |
|---|---|---|
| Nutzersicht (Standard) | immer `llm`; ohne Key oder bei LLM-Fehler automatisch Regelanalyse mit Hinweis in `notices` | keine |
| Entwicklersicht (`DEVELOPER_MODE=true`) | `method` aus der Anfrage (`llm` \| `rules`); `rules` ruft nie OpenAI auf und erzeugt keinen Fallback-Hinweis | „Methode zur Ableitung“ auf der Startseite |

Der Zwang auf `llm` erfolgt in `backend/api/routes.py` (`_analysis_method`); die Fallback-Logik ist für beide Sichten dieselbe.

---

## 1. Übersicht und Leitprinzipien

Die Anforderungsanalyse bildet das Bindeglied zwischen der wissenschaftlichen Fragestellung des Forschenden und den nachgelagerten Such- und Empfehlungsdiensten.

```
+-------------------------------------------------------------+
|                      Forschungsfrage                        |
|   (Freitext, max. 2000 Zeichen, z. B. auf Deutsch/Englisch) |
+-------------------------------------------------------------+
                               |
                               v
             +----------------------------------+
             |  Verfahren (je nach Sicht):      |
             |  Nutzersicht: immer `llm`        |
             |  (Regel-Fallback automatisch)    |
             |  Entwicklersicht: `method` =     |
             |  `llm` oder `rules` (manuell)    |
             +----------------------------------+
                               |
             +-----------------+-----------------+
             |                                   |
             v                                   v
   [LLM-basierte Analyse]              [Regelbasierte Analyse]
   (OpenAI Chat Completions            (Inhaltswörter, Tokenizer,
    mit Structured Outputs /            Regex, Konzeptlexikon
    Pydantic-Schema & Streaming)        `backend/core/lexicon.py`)
             |                                   |
             +-----------------+-----------------+
                               |
                               v
             +-----------------------------------+
             |       Validierung & Bereinigung   |
             |   (Origin, Confidence, Truncation)|
             +-----------------------------------+
                               |
                               v
             +-----------------------------------+
             |       RequirementProfile          |
             |  (editierbar durch den Forschenden|
             |   Rückfragen zu max. 3 Feldern)   |
             +-----------------------------------+
```

### Leitprinzipien der Anforderungsanalyse:
1. **Keine Datensatz-Halluzinationen**: Das Sprachmodell interpretiert *ausschließlich* die Forschungsfrage und deren semantischen Datenbedarf. Es kennt den Bundesbank-Katalog, Datensatznamen, Identifikatoren und Mapping-Tabellen nicht und besitzt dafür keine Felder im Schema.
2. **Deterministische Herkunftskennzeichnung (`Origin`)**: Jedes extrahierte Element wird serverseitig als `explicit` (wörtlich im Fragetext nachweisbar) oder `inferred` (fachlich abgeleitet) klassifiziert.
3. **Konfidenzstufen (`Confidence`)**: `high` (nur bei expliziter Nennung), `medium` (plausible fachliche Ableitung) oder `low` (heuristische Vermutung).
4. **Ausgewiesener Fallback**: Scheitert der LLM-Aufruf (fehlender API-Key, Timeout, Netzwerk- oder Validierungsfehler), schaltet das System transparent auf die regelbasierte Analyse um und weist dies in `notices` und `analysis_mode` aus. Die Entscheidung trifft allein das Backend (`ResearchAnalyzer.analyze`), unabhängig von der Sicht.
5. **Prompt-Injection-Schutz**: Die Nutzereingabe wird in `<forschungsfrage>`-Tags gekapselt und im System-Prompt strikt als zu analysierendes Datenobjekt deklariert.
6. **Volle Nutzerkontrolle**: Das erzeugte Profil ist ein veränderbarer Vorschlag. Der Forschende kann alle Felder im UI anpassen, bevor die Suche ausgeführt wird.

---

## 2. LLM-basierte Analyse (`OpenAIAnalyzer`)

### 2.1 Modell & Schema-Spiegelung
Die LLM-Analyse nutzt die OpenAI Chat Completions API (Standard `gpt-4.1-mini`, über `OPENAI_MODEL` konfigurierbar) mit **Structured Outputs** (`response_format=LLMAnalysis`).

Das Spiegelmodell [`backend/models/llm_schema.py`](backend/models/llm_schema.py:1) definiert das JSON-Schema für den OpenAI Strict Mode:
- **Keine Default-Werte oder Pydantic-Constraints** (vom OpenAI Strict Mode zwingend gefordert).
- **Parallele Pflege**: Neue Profilfelder müssen synchron in [`backend/models/requirements.py`](backend/models/requirements.py:1) und [`backend/models/llm_schema.py`](backend/models/llm_schema.py:1) gepflegt werden.

### 2.2 System-Prompt & Extraktionsregeln
Der System-Prompt ([`backend/services/research_analyzer.py`](backend/services/research_analyzer.py:52)) instruiert das Modell präzise:
- **`required_information`**: Konkrete Variablen und Informationsbedarfe. Jeder Bedarf erhält:
  - `role`: Ökonomisch-methodische Rolle:
    - `dependent`: Zu erklärende Zielgröße (z. B. Unternehmensgewinn, Kreditausfall).
    - `explanatory`: Erklärende / unabhängige Variable (z. B. geldpolitischer Schock, FDI).
    - `control`: Kontroll- und Kovariatenvariable (z. B. Unternehmensgröße, Branche).
    - `context`: Institutioneller oder makroökonomischer Rahmen.
    - `unknown`: Wenn Rolle unklar.
  - `search_terms`: 2–5 englische Fachbegriffe je Bedarf (da die Datensatzbeschreibungen im Metadatenkatalog in englischer Sprache vorliegen).
- **`time_period`**: Start- und Endjahr als Integer; `null`, wenn nicht genannt oder eindeutig ableitbar.
- **`frequency`**: Gewünschte Datenfrequenz aus `Daily`, `Monthly`, `Quarterly`, `Bi-annual`, `Annual`.
- **`observation_units` / `analysis_levels`**: Trennung zwischen Beobachtungsebene (z. B. Banken, Unternehmen, Haushalte) und Analyseebene.
- **`open_questions`**: Maximal 3 präzise Rückfragen, beschränkt auf die wesentlichen Dimensionen `required_information`, `time_period` und `geographic_scope`.
- **Priorität (`priority`)** je Angabe (`research_subjects`, `required_information`, `observation_units`, `analysis_levels`, `time_period`, `frequency`, `geographic_scope`, `linkage_requirements`); `research_objective` hat bewusst keine. Der Prompt vergibt `mandatory` **restriktiv** (siehe 2.5).

### 2.3 Streaming und Vorschau (`preview_from_snapshot`)
Der Streaming-Endpunkt (`POST /api/analyze/stream`) liefert NDJSON-Events in Echtzeit:
1. `{"type": "preview", "data": {...}}`:
   - Erzeugt über [`preview_from_snapshot`](backend/services/research_analyzer.py:146) mittels `jiter.from_json(..., partial_mode="on")`.
   - Enthält ausschließlich bereits syntaktisch abgeschlossene Einträge (erkennbar am Vorhandensein des nachfolgenden Feldes `origin`).
   - Dient reinen UI-Visualisierungszwecken und wird niemals für Suchen oder Weiterverarbeitungen genutzt.
2. `{"type": "final", "data": {...}}`:
   - Das vollständig übertragene, validierte und bereinigte `RequirementProfile`.

### 2.4 Serverseitige Nachbereinigung (`profile_from_llm`)
Nach dem Empfang der LLM-Antwort führt das Backend eine deterministische Bereinigung durch:
- **Wortstammabgleich für `Origin.EXPLICIT`**: Eine Angabe darf nur dann `explicit` sein, wenn ihr Wortstamm tatsächlich im Text der Forschungsfrage vorkommt (`_origin()`). Andernfalls wird sie auf `inferred` herabgestuft.
- **Konfidenz-Korrektur**: Wenn `origin != explicit`, wird `Confidence.HIGH` automatisch auf `Confidence.MEDIUM` korrigiert.
- **Deduplizierung & Längenbegrenzung**: Begrenzung der Listenlängen (z. B. max. 12 Informationsbedarfe, max. 40 Suchbegriffe, max. 300 Zeichen pro Textfeld).
- **Plausibilisierung von Zeiträumen**: Jahre außerhalb von 1800–2100 oder Endjahre vor Startjahren werden verworfen.
- **Absicherung der Priorität** (`_priority_fields`): siehe 2.5.

### 2.5 Priorisierung der Anforderungen (`mandatory` | `preferred` | `optional`)
Jede Angabe trägt `priority`, `priority_origin` (`explicit`|`inferred`|`user`|`unknown`), `priority_confidence` und `priority_rationale` (`Prioritized` in [`backend/models/requirements.py`](backend/models/requirements.py)). Sie sind strikt getrennt von `origin`/`confidence` der Angabe selbst. Ohne Einstufung gilt `preferred`/`unknown`/`low`.

**Prompt (`SYSTEM_PROMPT`)**: `mandatory` nur, wenn ohne die Angabe ein Datensatz für die Frage ungeeignet wäre: ausdrücklich geforderte Angaben, soweit für die Frage tragend, oder fachlich abgeleitete, deren Unverzichtbarkeit aus Frage und Forschungsdesign folgt (Hauptvariable). Bloß plausible/typische Informationen, ersetzbare Kontrollvariablen/Kontextinformationen/alternative Operationalisierungen, Zeitraum, Frequenz, Geografie, Beobachtungseinheit und Analyseebene sind nicht pauschal zwingend; technische Verknüpfungsvoraussetzungen (Identifikatoren, Schlüssel, `linkage_requirements`) nie. Nicht ausreichend begründbar → `preferred`.

**Serverseitige Absicherung (`_priority_fields`)** – „zwingend“ ist die Ausnahme und bleibt nur bestehen, wenn
1. die Angabe keine `linkage_requirements`-Angabe ist (nie `mandatory`),
2. sie keine Kontroll-/Kontextvariable ist (`role` `control`/`context`), es sei denn sie wurde ausdrücklich gefordert **und** begründet (ausdrückliche Nennung allein genügt nicht),
3. die Einstufung nicht `low` ist und
4. eine **abgeleitete** Einstufung (`inferred`) begründet **und** mit `priority_confidence=high` erfolgte. `inferred` + `medium` bleibt nicht zwingend; ausdrücklich geforderte Angaben (`explicit`, Wert steht selbst in der Frage) brauchen keine abgeleitete Sicherheit.

Entscheidung zur Regel „high“: Die bisherige Regel „`high` nur bei ausdrücklicher Einstufung“ entfällt für `priority_confidence`, weil Hauptvariablen (z. B. `role` `dependent`/`explanatory`) auch fachlich abgeleitet unverzichtbar sein können; `high` + Begründung ist jetzt die Hürde für abgeleitetes `mandatory`. Die Sicherheit der Angabe (`confidence`) bleibt davon unberührt (`high` nur bei expliziter Nennung).

Andernfalls: Herabstufung auf `preferred`, Vermerk „Von „zwingend“ auf „gewünscht“ gesetzt: <Grund>.“ in `priority_rationale`. Bei Unsicherheit sinkt `priority_confidence` auf `low` (löst die Rückfrage zur Priorität aus), bei struktureller Herabstufung (Verknüpfung, Kontextrolle) auf `medium`. Ein Zeitraum/eine Frequenz ohne Wert ist nie `mandatory`. Der Regel-Fallback bleibt `preferred`/`inferred`/`low`. Schritt 2 wertet die Priorität aus (siehe `02_DATENSATZSUCHE_EINZELN.md`); das UI zeigt sie in Schritt 1 bewusst nicht.

---

## 3. Regelbasierte Analyse (`profile_from_rules`)

Die regelbasierte Analyse ([`backend/core/question_analysis.py`](backend/core/question_analysis.py:1)) arbeitet vollständig lokal, deterministisch und ohne externe API-Abhängigkeiten.

### 3.1 Komponenten & Ablauf:
1. **Tokenisierung & Normalisierung**:
   - Zerlegung in Kleinbuchstaben-Tokens via Regex `[a-zäöüß0-9\-]+`.
   - Filterung von deutschen und englischen Stoppwörtern (`STOPWORDS_DE_EN`) sowie fragespezifischen Füllwörtern (`EXTRA_STOPWORDS`).
2. **Konzeptlexikon (`backend/core/lexicon.py`)**:
   - Vordefinierte volkswirtschaftliche und finanzwirtschaftliche Konzeptknoten (`CONCEPTS`), z. B. `kredit`, `fdi`, `inflation`, `banken`, `zinsen`.
   - Jeder Treffer expandiert in autoritative, englische Fachtermini (`expansion`), die direkt in die Suchbegriffe einfließen.
3. **Trigger-Tabellen**:
   - **Beobachtungseinheiten** (`UNIT_TRIGGERS`): Zuordnung von Begriffen wie „Firma“, „Konzern“ $\to$ `Unternehmen`.
   - **Frequenzen** (`FREQUENCY_TRIGGERS`): Zuordnung von „monatlich“, „quartalsweise“ $\to$ Periodizitäten.
   - **Regionen** (`REGION_TRIGGERS`): Zuordnung von „deutschland“, „eurozone“ $\to$ geografischer Raum.
4. **Zeitraumextraktion (`extract_period`)**:
   - Regex-Erkennung von 4-stelligen Jahreszahlen (`1800`–`2099`).
   - Ausschluss historischer Dekadenmarker (z. B. „1920er“).
   - Erkennung von offenen Zeiträumen bei Signalwörtern wie „ab“, „seit“, „since“.

### 3.2 Ergebnis der Regelanalyse
Alle regelbasiert erzeugten Items erhalten die Herkunft `Origin.INFERRED` und `Confidence.LOW` bzw. `Confidence.MEDIUM`.

---

## 4. Transparenz, Rückfragen und Nutzerschnittstelle

### 4.1 Modus-Transparenz
Das resultierende `RequirementProfile` enthält:
- `analysis_mode`: `"llm"` oder `"rule_based"`.
- `notices`: Liste von Benutzerhinweisen (z. B. Grund für einen Fallback).
- `assumptions`: Dokumentierte Annahmen der Analyse.

### 4.1a Terminal-Log (`describe_profile`)
`ResearchAnalyzer.analyze` und `analyze_stream` schreiben die abgeleiteten Anforderungen mit `describe_profile` ins Server-Log (`matchmaking.analyzer`, INFO): je Angabe Priorität, `priority_origin`/`priority_confidence`, `origin`/`confidence` und Begründung, einzeilig (kein Umbruch durch Nutzer- oder LLM-Text); API-Schlüssel oder Fehlerdetails stehen nicht darin.

### 4.2 Gezielte Rückfragen (`refresh_open_questions`)
Um den Forschenden nicht mit Formularen zu überlasten, generiert das System maximal 3 gezielte Rückfragen (`MAX_OPEN_QUESTIONS = 3`), priorisiert nach:
1. `required_information` (Variablen / Datenbedarf fehlen)
2. `time_period` (Zeitraum unbekannt)
3. `geographic_scope` (Untersuchungsraum unklar)

Alle weiteren Profilfelder (z. B. Beobachtungseinheiten, Frequenz) verbleiben im Datenmodell, werden jedoch nicht als aktive Formularfragen aufgedrängt.
