# Project Documentation Rules (Non-Obvious Only)

- Zwei Sichten über `DEVELOPER_MODE` (Backend, Standard aus): Nutzersicht ohne Verfahrenswahl (Backend erzwingt LLM bzw. hybrid mit automatischem Fallback auf Regeln bzw. BM25), Entwicklersicht mit freier Wahl. Doku dazu: `docs/KI_ANWENDUNGSVERSTAENDNIS.md` Abschnitt 2.1, `README.md` („Nutzersicht und Entwicklersicht“). Die Doku-Abschnitte zu „Methode zur Ableitung“/„Suchverfahren“ beschreiben die Entwicklersicht.

- Das System liegt in `backend/` (FastAPI, `services/`, `core/` = Katalog-Loader, BM25, Lexikon, regelbasierte Analyse) und `frontend/`. Der frühere Ordner `matchmaking/` ist nach `backend/core/` verschoben. Architektur: `docs/ARCHITEKTUR.md`; ausführliches Anwendungsverständnis mit Nutzerverlauf und Edge Cases: `docs/KI_ANWENDUNGSVERSTAENDNIS.md`; Pipeline im Detail: `docs/01_DATENANFORDERUNGEN_ABLEITEN.md`, `docs/02_DATENSATZSUCHE_EINZELN.md`, `docs/03_DATENSATZKOMBINATIONEN_UND_EMPFEHLUNG.md`; fachliche Herkunft der Entscheidungen: `docs/KONZEPT.md`; Bedienung: `README.md`.
- Daten liegen in `data/` (Katalog, Mapping), Gespräche in `context/`. Die PDFs/Audio in `context/` sind Rohquellen; kanonisch ist `context/Gesprächs-_und_Interviewdokumentation.md` (Kapitel 4 = Synthese).
- Aussagen-Tags: `[A]` Paraphrase, `[Z]` Zitat, `[G]` Gruppe, `[D]` Ableitung der Dokumentation, `[U]` unsicher. Nur `[A]`/`[Z]` als Expertenaussage wiedergeben. In `docs/KONZEPT.md` ist je Entscheidung getrennt: Expertenaussage, eigene Ableitung `[D]`, Annahme.
- Transkriptfehler: „Vista DOM“ = BISTA-DOM, „Racket Lineage“ = Record Linkage, „RDSC“/„FDZ“ = FDSZ. RIAD-Langform ist unverifiziert.
- `mapping.json` enthält Identifikator-Paare, keine Datensatzbeziehungen. „Dokumentierte Verknüpfungsmöglichkeit“ ≠ erfolgreicher Join; „keine erkannt“ ≠ „nicht kombinierbar“.
- Fehlendes `end_year` = „Ende nicht dokumentiert“, nicht „laufend“.
- Bundesbank dient nur als Anwendungsbeispiel. Ziel ist ein übertragbarer Workflow für Economics/Finance.
