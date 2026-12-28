# Konzept: Data-Matchmaking (Prototyp)

Stand: 27.12.2026 · Seminarprojekt Frankfurt UAS, Gruppe 6

Dieses Dokument beschreibt **Ziel, fachliche Bewertungslogik und die Herkunft der Entwurfsentscheidungen**. Die technische Umsetzung steht in [`ARCHITEKTUR.md`](ARCHITEKTUR.md), die Details der drei Pipeline-Schritte in [`01_DATENANFORDERUNGEN_ABLEITEN.md`](01_DATENANFORDERUNGEN_ABLEITEN.md), [`02_DATENSATZSUCHE_EINZELN.md`](02_DATENSATZSUCHE_EINZELN.md) und [`03_DATENSATZKOMBINATIONEN_UND_EMPFEHLUNG.md`](03_DATENSATZKOMBINATIONEN_UND_EMPFEHLUNG.md).

Es unterscheidet durchgängig zwischen

- **Expertenaussage** (aus der Gesprächsdokumentation `context/Gesprächs-_und_Interviewdokumentation.md`, Kennzeichnung `[A]`/`[Z]`, Quellen-IDs wie `GES-002`, `INT-001`),
- **eigener Ableitung** (`[D]`: Entscheidung der Projektgruppe bzw. des Entwicklers, von niemandem so gesagt),
- **Annahme** (im Prototyp ausdrücklich getroffen und in der Ausgabe als solche ausgewiesen).

Der Ordner `context/` ist Bundesbank-intern und nicht Teil des Repositorys (`.gitignore`).

## 1. Ziel und Abgrenzung

Aus einer Forschungsfrage werden Datenanforderungen abgeleitet, passende Datensätze aus `data/datasets.json` (34 Datensätze) gefunden, je Dimension geprüft und auf dokumentierte Kombinierbarkeit anhand der Metadaten und `data/mapping.json` untersucht. Die Ausgabe nennt Gründe, Einschränkungen und fehlende Informationen. **Die Entscheidung bleibt beim Forschenden.**

**Bewusst nicht Teil des Prototyps:** Joins auf Rohdaten, Match Rates, Bewertung einzelner Variablen, Datenbank, Nutzerverwaltung, ein Gesamtscore, eine „objektiv beste Kombination“.

**Eingesetzte Verfahren:** Sprachmodell (OpenAI, optional) nur zur Interpretation der Forschungsfrage; BM25 (eigene Implementierung) und Embeddings (optional) für die Suche; NetworkX für dokumentierte Verknüpfungspfade; alles übrige regelbasiert und deterministisch. Ohne API-Key läuft der Prototyp vollständig mit Regelanalyse und BM25. Frontend: FastAPI + Vanilla-JS, lokal an `127.0.0.1` oder als Vercel-Deployment.

## 2. Pipeline im Überblick

```mermaid
flowchart LR
    Q[Forschungsfrage] --> S1[Schritt 1<br/>Anforderungsprofil<br/>LLM oder Regeln]
    S1 --> S2[Schritt 2<br/>Suche und Einzelprüfung<br/>BM25, Embeddings, RRF]
    CAT[(datasets.json)] --> S2
    S2 --> S3[Schritt 3<br/>Kombination und Empfehlung<br/>NetworkX, Ranking]
    MAP[(mapping.json)] --> S3
    S3 --> OUT[Hauptempfehlung, Alternativen,<br/>weitere Datensätze, Einschränkungen,<br/>fehlende Informationen]
```

| Schritt | Fachliche Aufgabe | Dokument |
|---|---|---|
| 1 | Forschungsfrage in ein editierbares Profil mit Herkunft und Sicherheit je Angabe überführen; gezielte Rückfragen | `01_…` |
| 2 | Katalog filtern und durchsuchen; je Datensatz Eignung (Zeit, Frequenz, Einheit, …) und Bedarfsabdeckung ausweisen | `02_…` |
| 3 | Einzeldatensätze und Kombinationen bilden, Verknüpfbarkeit prüfen, Hauptempfehlung und Alternativen ableiten | `03_…` |

## 3. Fachliche Bewertungslogik

### 3.1 Anforderungsprofil (Schritt 1)

Das Profil enthält Forschungsgegenstände, benötigte Informationen (je mit methodischer Rolle `dependent`, `explanatory`, `control`, `context`), Beobachtungseinheiten, Analyseebenen, Zeitraum, Frequenz, Untersuchungsraum, Suchbegriffe und Synonyme. Jede Angabe trägt eine **Herkunft** (`explicit` = steht in der Frage, `inferred` = abgeleitet, `user` = vom Nutzer, `unknown`) und eine **Sicherheit** (`high`/`medium`/`low`). Die Extraktion ist unscharf, deshalb ist sie immer sichtbar und änderbar.

Das Ableitungsverfahren (`llm` | `rules`) ist eine technische Entscheidung, keine fachliche. In der **Nutzersicht** (Standard) trifft sie das Backend: immer LLM, bei fehlendem Key oder Fehler ausgewiesener Fallback auf die Regelanalyse. Nur in der **Entwicklersicht** (`DEVELOPER_MODE=true`) wählt man das Verfahren, um beide gezielt zu testen. Rückfragen gibt es nur zu den drei wesentlichen Feldern `required_information`, `time_period` und `geographic_scope` (höchstens 3). Weitere Felder bleiben im Modell, werden aber nicht als Formularpflicht aufgedrängt. Die Laufend-Annahme bei fehlendem Endjahr (3.4) ist nicht Teil der Frage und steht als eigene, abschaltbare Nutzerannahme separat.

### 3.2 Suche (Schritt 2)

Standard ist `hybrid`. In der Nutzersicht gilt immer `hybrid`; ohne Key oder Embeddings fällt die Suche ausgewiesen auf BM25 zurück. Nur in der Entwicklersicht lassen sich `bm25`, `embedding` und `hybrid` frei wählen. Die Suchbegriffe entstehen aus dem Profil, einem Konzeptlexikon (deutsch → englische Katalogbegriffe) und ausdrücklich genannten Datensatzkürzeln. Strukturierte Filter schließen Datensätze mit Grund aus; der Ausschluss wird gemeldet. Ein unbekanntes Ende schließt nie aus.

Begründung: BM25 mit Lexikon ist transparent und ohne Trainingsdaten nachvollziehbar `[D]`; Embeddings finden Datensätze ohne Wortüberschneidung `[D]`; die Fusion per RRF vermeidet ein selbst gewichtetes Score-Modell `[D]`. BM25 ist selbst implementiert, weil `rank-bm25` nicht mehr gepflegt wird (Pflegeregel in `security.md`).

**Der Rang ist nur eine Suchreihenfolge.** Der RRF-Wert wird nirgends angezeigt und ist kein Qualitätsurteil (GES-005: kein Gesamtscore, Raster mit Schwellen statt Score).

### 3.3 Einzelprüfungen

Je Datensatz genau ein Status pro Prüfung, **ohne Gesamtscore**:

| Prüfung | Quelle im Katalog | Besonderheit |
|---|---|---|
| Zeit | `start_year`, `end_year` | Jahresebene; siehe 3.4 |
| Frequenz | `periodicity` | feinere Katalogfrequenz ist erfüllt (Aggregation, Annahme), gröbere ist `conflict` |
| Beobachtungseinheit | `category` | Heuristik, kein Katalogfeld; Abweichung ist `limited`, nie `conflict` |
| Räumliche Abdeckung | – | mit Anforderung immer `unknown` |
| Variablen | – | immer `unknown` (kein Variablenverzeichnis) |
| Identifikatoren | `identifiers`, `mapping.json` | Hinweis auf Verknüpfbarkeit |

Status: `ok`, `limited`, `conflict`, `unknown`, `not_evaluated`. **`unknown`** heißt, der Katalog gibt keine Auskunft. **`not_evaluated`** heißt, es gibt keine Anforderung. **`conflict`** ist ein dokumentierter Widerspruch. Keiner davon ist „nicht erfüllt“ im Sinne eines Scores. Die Bedarfsabdeckung je Informationsbedarf ist ein **Textindiz** (BM25 ≥ 50 % des besten Werts oder Top 3 der Semantik), kein Beleg.

### 3.4 Zeit: „Ende nicht dokumentiert“

Der Katalog hat keine Laufend-Markierung. Ein fehlendes `end_year` (15 von 34 Datensätzen) heißt deshalb **„Ende nicht dokumentiert“** (`TimeSpan.end_status`), nicht „laufend“. Reicht nur der Beginn aus, ist der Zeitstatus `unknown`, nicht `ok`. Nur wenn der Nutzer ausdrücklich die Annahme „fehlendes Ende = laufend“ aktiviert (`assume_open_end_ongoing`), wird so gerechnet; die Annahme steht dann in Begründung und Einschränkungen. Monats- und Quartalsangaben gehen nicht in den Status ein.

Zeit ist die einzige Prüfung mit K.-o.-Wirkung, und nur bei **dokumentiertem** Widerspruch. Der gesuchte Zeitraum schließt zudem nur aus, wenn er als **zwingend** eingestuft ist (`time_period.priority == mandatory`, Schritt 1); bei `preferred`/`optional` bleibt der Datensatz mit Status `conflict` sichtbar:

- **Filter** (Schritt 2): kein dokumentierter Overlap mit einem zwingenden gesuchten Zeitraum blendet den Datensatz aus, mit Grund (abschaltbar über `apply_time_filter`).
- **Verbundene Kombination** (Schritt 3): ohne gemeinsamen Zeitraum der Datensätze untereinander (unabhängig von der Priorität) oder ohne Überdeckung eines zwingenden gesuchten Zeitraums `conflict`, die Menge wird verworfen.
- **Unverbundene Kombination**: fehlende Überschneidung ist kein K.-o., sondern `limited`/`unknown` (getrennte oder vergleichende Nutzung).

Herkunft: Dass zeitlicher Overlap harte Voraussetzung für eine Verknüpfung ist, nennen die Gespräche (INT-001, GES-002) als Expertenaussage. Die Umsetzung auf Jahresebene, die Beschränkung auf genau diese Dimension und die Unterscheidung verbunden/unverbunden sind eigene Ableitungen `[D]`.

### 3.5 Verknüpfbarkeit (Schritt 3)

**Dokumentierte Verknüpfungsmöglichkeit, nicht nachgewiesene Verknüpfung:**

- *Direkt* (`direct`): gemeinsamer Identifikator. Fehlt eine gemeinsame Form (anonymisiert/original), steht ein Hinweis.
- *Indirekt* (`indirect`): kürzester Pfad über Mapping-Tabellen in `mapping.json` mit Anzahl der Schritte. `mapping.json` wird als ungerichteter Graph gelesen.
- *Keine erkannt* (`none`): „keine dokumentierte Verknüpfungsmöglichkeit anhand der Metadaten erkannt“. Das heißt **nie** „nicht kombinierbar“.

Sechs Datensätze (`BAKIS-M`, `BAKIS-W`, `PHF`, `FLS`, `BOP-HH`, `RWI-GEO-RED`) haben im Katalog keine Identifikatoren; drei Identifikatoren (`SYSNR`, `ISIN`, `PATSTAT_CD`) stehen nur im Katalog, vier (`BVD_CD`, `DE_BAKISN_CD`, `EUTL_ID`, `SCHUFA_ID`) nur im Mapping. Fehlende Einträge bedeuten „nicht dokumentiert“, nicht „nicht vorhanden“. Der Wortlaut ist in Texten, UI und Tests abgesichert (`LABEL_*`).

**Empirische Qualität** (Match Rate, Join-Verlust, Anteil fehlender IDs, tatsächliche Beobachtungsüberschneidung) ist immer „**nicht geprüft**“. Laut GES-002/INT-001 werden diese Werte meist nicht veröffentlicht; der Prototyp liest keine Rohdaten.

### 3.6 Empfehlung (Schritt 3)

Die Empfehlung trennt drei Fragen, die nicht vermischt werden: **Relevanz** (Suchrang), **Eignung** (Einzelprüfungen) und **Kombinierbarkeit** (Verknüpfungsgraph). Die Mapping-Struktur bestimmt nie Rang oder Trefferauswahl, sondern nur die Zulässigkeit verbundener Mengen und deren Beschreibung.

Vorgeschlagen werden **Einzeldatensätze und Kombinationen** (2 bis 3 Datensätze, Standard):

- Einzeldatensatz, wenn er den Bedarf eigenständig abdeckt (sparsamste Lösung, keine Join-Verluste).
- Verbundene Kombination bei dokumentierter Verknüpfung aller Paare (Spannbaum, eine Zusammenhangskomponente).
- Unverbundene Kombination nur bei inhaltlicher Komplementarität (komplementäre Rollen oder unterscheidbare Bedarfsabdeckung), ausdrücklich als „keine dokumentierte Verknüpfung“ gekennzeichnet.
- Laut Katalog nicht unterscheidbare Varianten (`BAKIS-M/BAKIS-W`, `BISTA-DOM/BISTA-MOF`, `SITS/SIFCT`) werden nie kombiniert. Die Erkennung leitet sich aus dem Katalog ab (gleiche Periodizität, Kategorie, Identifikatoren, Zeitraum, Teilbestände identisch oder Teilmenge).

Die Reihenfolge ist ein lexikographischer Sortierschlüssel (Abdeckung, Komplementarität, Zeitstatus, Kompatibilität, Größe, Suchrang, Alphabet), **kein Score**. Ein Dominanzfilter unterdrückt echte Redundanzen, behält aber Kandidaten mit Zeit- oder Frequenzvorteil als Alternative. Ergebnis: eine `primary_recommendation` (Hauptempfehlung), `alternatives` und `further_datasets` (relevante, aber nicht kombinierte Treffer, ausdrücklich nicht ausgeschlossen). Jeder Vorschlag weist abgedeckte und offene Informationsbedarfe, Einschränkungen und Unbekanntes aus. Die Hauptempfehlung ist ein begründeter Vorschlag, keine objektiv beste Lösung.

## 4. Herkunft der Entwurfsentscheidungen

| Entscheidung | Herkunft |
|---|---|
| Direkter Join über denselben Identifikator ist besser als indirekt; längere Ketten bedeuten mehr Informationsverlust | Expertenaussage (GES-002) |
| Gleicher Identifikator garantiert keinen Overlap; Anteil fehlender IDs ist ein Prüfmerkmal | Expertenaussage |
| Zeitlicher Overlap ist harte Voraussetzung, Frequenzunterschiede meist lösbar | Expertenaussage (INT-001) |
| Missings und Overlap werden meist nicht veröffentlicht → fehlende Information kenntlich machen | Expertenaussage |
| Raster mit Schwellen statt Gesamtscore; Zugriffsregeln zunächst im Idealfall | Expertenaussage (GES-005) |
| Eingeschränkte Datensätze zeigen statt ausblenden; Empfehlungen überschaubar halten | Expertenaussage (INT-001) |
| Zusatzvorschläge sind möglich und müssen fachlich geprüft werden | Expertenaussage (INT-002) |
| Das LLM interpretiert nur die Frage und kennt weder Katalog noch Mapping | Projektentscheidung `[D]` |
| Herkunft und Sicherheit je Angabe, Nutzer kann alles ändern | eigene Ableitung `[D]` |
| Rückfragen nur zu Informationen, Zeitraum und Raum (höchstens 3) | eigene Ableitung `[D]` |
| Nutzersicht ohne Verfahrenswahl (Backend wählt LLM bzw. hybrid mit ausgewiesenem Fallback), Entwicklersicht mit freier Wahl (`DEVELOPER_MODE`); ausdrücklich gewählte Embedding-Suche wechselt nie still auf BM25 | Projektentscheidung `[D]` |
| BM25 mit Lexikon, ergänzt um Embeddings, Fusion per RRF | Projektentscheidung `[D]` |
| Schwelle 50 % des besten BM25-Werts bzw. Semantik-Top 3 für „deckt möglicherweise ab“ | eigene Ableitung `[D]`, nur Textindiz |
| Beobachtungseinheit aus `category` | eigene Heuristik `[D]` |
| Aggregation feiner → gröber gilt als erfüllt | Annahme (INT-001: „meist lösbar“), in der Ausgabe ausgewiesen |
| Fehlendes Ende = „nicht dokumentiert“, Laufend nur per ausdrücklicher Nutzerannahme | eigene Ableitung `[D]` |
| K.-o. nur für die Zeit und nur bei dokumentiertem Widerspruch und zwingendem Zeitraum; bei unverbundener Nutzung kein K.-o. | eigene Ableitung `[D]` (Grundsatz INT-001/GES-002) |
| Einzeldatensätze als gleichwertige Kandidaten neben Kombinationen (Parsimonie) | eigene Ableitung `[D]` |
| Unverbundene, komplementäre Kombinationen zulassen, aber klar als „keine dokumentierte Verknüpfung“ kennzeichnen | eigene Ableitung `[D]` |
| Mapping bestimmt nie Rang oder Auswahl, nur Zulässigkeit und Beschreibung | eigene Ableitung `[D]`; kein Gesamtscore: GES-005 |
| Lexikographischer Sortierschlüssel und Dominanzfilter | eigene Ableitung `[D]` |
| Hauptempfehlung mit höchstens 3 Datensätzen und wenigen Alternativen | eigene Ableitung `[D]`; überschaubare Zahl INT-001 |

Aussagen mit `[D]` oder `[U]` in der Gesprächsdokumentation werden nicht als Expertenaussage wiedergegeben.

## 5. Qualitätssicherung und Evaluation

**Automatisierte Tests** (172, `.venv/bin/python -m pytest tests -q`) sichern Logik und Wortlaute ab: Katalogverarbeitung und Pflichtfelder, Mapping in beide Richtungen, „Ende nicht dokumentiert“ und Laufend-Annahme nur mit Flag, Wortlaut „keine dokumentierte Verknüpfungsmöglichkeit“, direkte und indirekte Pfade, BM25-Reproduzierbarkeit, Schema-Isolation des LLM, Fallback-Verhalten, Streaming-Vorschau, Suchverfahren-Wahl, Nutzer- und Entwicklersicht inklusive automatischer Fallbacks (`tests/test_view_modes.py`), Empfehlungsszenarien (Einzel, verbunden, unverbunden, Dominanz, Zeitdisjunktheit) und ein Frontend-Test (kein `innerHTML`). OpenAI wird nie echt aufgerufen (`FakeBackend`, `FakeEmbedder`).

**Plausibilitätsszenarien:** Acht Fälle aus der Ground Truth (GT_001, 002, 003, 011, 012, 017, 019, 022) prüfen, dass die erwartete Konstellation (z. B. `MiDi` + `JANIS-Ustan` indirekt, `AUSTA` + `BISTA-DOM` direkt, `AUSTA` als Einzeldatensatz, `BOP-HH` + `BOP-F` ohne dokumentierte Verknüpfung) herauskommt. Das sind Regressions- und Plausibilitätstests, **keine Genauigkeitsmessung**.

**Keine Trefferqualitätsmessung.** Die frühere Evaluation (Recall@k, Precision@k gegen die Ground Truth) gehörte zur Vorversion mit reiner BM25-Suche und ist nicht mehr Teil des Repositorys. Ihre Zahlen sind auf das heutige System (LLM-Profil, Embeddings, Kombinationen) nicht übertragbar und werden hier bewusst nicht wiedergegeben. Die Produktivlogik liest keine Ground-Truth-Datei (ein Test prüft das).

Für eine belastbare Aussage wären nötig:

1. ein Test mit neuen, unabhängig formulierten Fällen (das Lexikon darf nicht auf bekannte Fälle nachjustiert werden),
2. die Bewertung der Zusatzvorschläge durch Fachpersonen (Counterfactual-Problem: die Ground Truth enthält nur die im Paper genannten Datensätze, INT-001/INT-002),
3. getrennte Auswertung von Regel- und LLM-Profil sowie BM25, Embedding und Hybrid.

## 6. Einschränkungen des Prototyps

- Kein Variablenverzeichnis, keine räumliche Abdeckung, kein Füllgrad, keine Beobachtungseinheit als Katalogfeld.
- Eine Mapping-Kante belegt nur die Existenz einer Mapping-Tabelle, nicht Qualität oder Match Rate.
- `periodicity` von `BISTA-DOM`/`BISTA-MOF` lautet „Annual“, der Name aber „Monthly …“. Die Varianten sind anhand der Metadaten kaum unterscheidbar.
- Das Konzeptlexikon (23 Konzepte) deckt nur bekannte Begriffe ab. Das Katalogvokabular ist englisch, Fragen sind meist deutsch; ohne LLM und Embeddings hängt die Suchqualität stark vom Lexikon ab.
- Rollen (abhängig/erklärend/…) kennt nur die LLM-Analyse. Ohne LLM zählen alle Bedarfe als zentral, und unverbundene Kombinationen werden seltener zugelassen.
- Die Bedarfszuordnung ist ein Textindiz auf Katalogtexten (nur die ersten 6 Bedarfe werden Datensätzen zugeordnet).
- Zugriffsregeln (`accessType`, `availableTo`) sind nicht Teil der Bewertung; der Prototyp geht vom Idealfall aus.
- Die Weitergabe von Antragsdaten ist rechtlich ungeklärt; es werden nur Katalog-Metadaten verwendet.
- Der Prototyp ist nicht für mehrere gleichzeitige Nutzer oder produktiven Betrieb ausgelegt.
