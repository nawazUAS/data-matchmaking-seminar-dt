"""SQLite-Persistenz des Expertentests (Standardbibliothek, keine zusätzliche Abhängigkeit).

FINAL (Expertensessions): `sessions` (Teilnehmer/Session, mit der verwendeten FINAL-Version), `case_runs` (ein
Workflow-Lauf je Fall und Session), `workflow_steps` (jedes abgespielte Ergebnis eines Workflow-Schritts als JSON,
unmittelbar nach Abschluss geschrieben), `ratings` (Fragebogenantworten, genau eine je Lauf) und `rating_drafts`
(unvollständige Antworten des gerade bearbeiteten Fragebogens).
DEV (Aufzeichnung): `recordings` (ein Durchlauf eines Ground-Truth-Falls) mit `recording_steps` (je Schritt ein
JSON-Dokument, unmittelbar nach erfolgreichem Abschluss geschrieben). Freigegebene Durchläufe sind unveränderlich.
Veröffentlichung: `final_versions` und `final_version_cases` (unveränderliche Kopien der freigegebenen Aufzeichnungen).
Schema-Änderungen laufen über `MIGRATIONS` und `PRAGMA user_version`. Sessions haben den Status `active`,
`completed` oder `reset` (verworfen; Daten bleiben erhalten).
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .cases import ExpertConflictError, ExpertTestError

SCHEMA_V1 = """
CREATE TABLE sessions (
    session_id TEXT PRIMARY KEY,
    participant_id TEXT NOT NULL UNIQUE,
    token_hash TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL CHECK (status IN ('active', 'completed')),
    current_case_index INTEGER NOT NULL,
    current_case_id TEXT NOT NULL,
    workflow_version TEXT NOT NULL,
    questionnaire_version INTEGER NOT NULL,
    config_json TEXT NOT NULL,
    started_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT
);
CREATE TABLE case_runs (
    run_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(session_id),
    case_index INTEGER NOT NULL,
    case_id TEXT NOT NULL,
    research_question TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('in_progress', 'completed')),
    started_at TEXT NOT NULL,
    completed_at TEXT,
    UNIQUE (session_id, case_index)
);
CREATE TABLE workflow_steps (
    step_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL REFERENCES case_runs(run_id),
    seq INTEGER NOT NULL,
    step_key TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('ok', 'error')),
    started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    UNIQUE (run_id, seq)
);
CREATE INDEX idx_steps_run_key ON workflow_steps (run_id, step_key, step_id);
CREATE TABLE ratings (
    rating_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL UNIQUE REFERENCES case_runs(run_id),
    session_id TEXT NOT NULL REFERENCES sessions(session_id),
    case_id TEXT NOT NULL,
    recommendation_step_id INTEGER REFERENCES workflow_steps(step_id),
    questionnaire_version INTEGER NOT NULL,
    q1_requirements TEXT NOT NULL,
    q2_overall TEXT NOT NULL,
    q3_content TEXT NOT NULL,
    q3_unit TEXT NOT NULL,
    q3_time TEXT NOT NULL,
    q3_space TEXT NOT NULL,
    q4_linkage TEXT NOT NULL,
    q5_composition TEXT NOT NULL,
    q6_confidence TEXT NOT NULL,
    q7_comment TEXT,
    submitted_at TEXT NOT NULL
);
"""
# V2: Status `reset`. SQLite kann CHECK-Constraints nicht ändern: Tabelle neu anlegen und Daten übernehmen
# (Fremdschlüsselprüfung ist während der Migration aus, siehe `_migrate`).
SCHEMA_V2 = """
CREATE TABLE sessions_new (
    session_id TEXT PRIMARY KEY,
    participant_id TEXT NOT NULL UNIQUE,
    token_hash TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL CHECK (status IN ('active', 'completed', 'reset')),
    current_case_index INTEGER NOT NULL,
    current_case_id TEXT NOT NULL,
    workflow_version TEXT NOT NULL,
    questionnaire_version INTEGER NOT NULL,
    config_json TEXT NOT NULL,
    started_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT
);
INSERT INTO sessions_new SELECT * FROM sessions;
DROP TABLE sessions;
ALTER TABLE sessions_new RENAME TO sessions
"""
# V3: DEV-Aufzeichnungen, FINAL-Versionen, Entwürfe. Als Liste einzelner Anweisungen, weil Trigger selbst Semikolons
# enthalten. Sessions der früheren Architektur (echte Läufe je Experte, ohne FINAL-Version) können nicht
# fortgesetzt werden: Sie werden als `reset` markiert, ihre Daten bleiben erhalten.
_IMMUTABLE = "RAISE(ABORT, 'Unveränderliche Daten: Änderung nicht erlaubt.')"
SCHEMA_V3 = [
    "ALTER TABLE sessions ADD COLUMN final_version INTEGER",
    "ALTER TABLE case_runs ADD COLUMN source_run_id TEXT",
    "UPDATE sessions SET status = 'reset' WHERE status = 'active' AND final_version IS NULL",
    """CREATE TABLE recordings (
        recording_id TEXT PRIMARY KEY,
        case_id TEXT NOT NULL,
        run_number INTEGER NOT NULL,
        research_question TEXT NOT NULL,
        workflow_version TEXT NOT NULL,
        configuration_json TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('in_progress', 'completed', 'failed')),
        approval TEXT NOT NULL CHECK (approval IN ('draft', 'approved', 'discarded')),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        completed_at TEXT,
        approved_at TEXT,
        discarded_at TEXT,
        UNIQUE (case_id, run_number)
    )""",
    """CREATE TABLE recording_steps (
        row_id INTEGER PRIMARY KEY AUTOINCREMENT,
        recording_id TEXT NOT NULL REFERENCES recordings(recording_id),
        seq INTEGER NOT NULL,
        step_id TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('ok', 'error')),
        started_at TEXT NOT NULL,
        completed_at TEXT NOT NULL,
        document_json TEXT NOT NULL,
        UNIQUE (recording_id, seq)
    )""",
    """CREATE TABLE final_versions (
        version INTEGER PRIMARY KEY,
        label TEXT NOT NULL,
        created_at TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        case_count INTEGER NOT NULL
    )""",
    """CREATE TABLE final_version_cases (
        version INTEGER NOT NULL REFERENCES final_versions(version),
        position INTEGER NOT NULL,
        case_id TEXT NOT NULL,
        run_id TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        recording_json TEXT NOT NULL,
        PRIMARY KEY (version, position),
        UNIQUE (version, case_id)
    )""",
    """CREATE TABLE rating_drafts (
        run_id TEXT PRIMARY KEY REFERENCES case_runs(run_id),
        answers_json TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    f"CREATE TRIGGER final_versions_frozen_u BEFORE UPDATE ON final_versions BEGIN SELECT {_IMMUTABLE}; END",
    f"CREATE TRIGGER final_versions_frozen_d BEFORE DELETE ON final_versions BEGIN SELECT {_IMMUTABLE}; END",
    f"CREATE TRIGGER final_cases_frozen_u BEFORE UPDATE ON final_version_cases BEGIN SELECT {_IMMUTABLE}; END",
    f"CREATE TRIGGER final_cases_frozen_d BEFORE DELETE ON final_version_cases BEGIN SELECT {_IMMUTABLE}; END",
    f"CREATE TRIGGER recordings_approved_frozen BEFORE UPDATE ON recordings WHEN OLD.approval = 'approved' "
    f"BEGIN SELECT {_IMMUTABLE}; END",
    f"CREATE TRIGGER recordings_never_deleted BEFORE DELETE ON recordings BEGIN SELECT {_IMMUTABLE}; END",
    f"CREATE TRIGGER recording_steps_frozen_i BEFORE INSERT ON recording_steps "
    f"WHEN (SELECT approval FROM recordings WHERE recording_id = NEW.recording_id) <> 'draft' "
    f"BEGIN SELECT {_IMMUTABLE}; END",
    f"CREATE TRIGGER recording_steps_frozen_u BEFORE UPDATE ON recording_steps BEGIN SELECT {_IMMUTABLE}; END",
    f"CREATE TRIGGER recording_steps_frozen_d BEFORE DELETE ON recording_steps BEGIN SELECT {_IMMUTABLE}; END",
]
MIGRATIONS = [SCHEMA_V1, SCHEMA_V2, SCHEMA_V3]

ANSWER_COLUMNS = ("q1_requirements", "q2_overall", "q3_content", "q3_unit", "q3_time", "q3_space",
                  "q4_linkage", "q5_composition", "q6_confidence", "q7_comment")


def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


class ExpertStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._migrate()
        except (OSError, sqlite3.Error) as exc:
            raise ExpertTestError("Die Datenbank des Expertentests konnte nicht geöffnet werden.") from exc

    @contextmanager
    def _tx(self, foreign_keys: bool = True) -> Iterator[sqlite3.Connection]:
        """Eine Transaktion je Aufruf (`BEGIN IMMEDIATE`): Schreibzugriffe sind serialisiert und atomar."""
        conn = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA foreign_keys = {'ON' if foreign_keys else 'OFF'}")
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")
        finally:
            conn.close()

    def _migrate(self) -> None:
        with self._tx(foreign_keys=False) as c:
            version = c.execute("PRAGMA user_version").fetchone()[0]
            if version > len(MIGRATIONS):
                raise ExpertTestError("Die Datenbank des Expertentests stammt von einer neueren Version.")
            for n in range(version, len(MIGRATIONS)):
                for statement in _statements(MIGRATIONS[n]):
                    c.execute(statement)
                c.execute(f"PRAGMA user_version = {n + 1}")
        conn = sqlite3.connect(self.path, timeout=15)
        try:
            conn.execute("PRAGMA journal_mode = WAL")  # außerhalb einer Transaktion; schont parallele Leser
        finally:
            conn.close()

    # ------------------------------------------------------------------ Sessions
    def create_session(self, *, session: dict[str, Any], first_run: dict[str, Any]) -> None:
        with self._tx() as c:
            c.execute("INSERT INTO sessions (session_id, participant_id, token_hash, status, current_case_index, "
                      "current_case_id, workflow_version, questionnaire_version, config_json, final_version, "
                      "started_at, updated_at) "
                      "VALUES (:session_id, :participant_id, :token_hash, 'active', :current_case_index, "
                      ":current_case_id, :workflow_version, :questionnaire_version, :config_json, :final_version, "
                      ":now, :now)", session)
            self._insert_run(c, first_run)

    @staticmethod
    def _insert_run(c: sqlite3.Connection, run: dict[str, Any]) -> None:
        c.execute("INSERT INTO case_runs (run_id, session_id, case_index, case_id, research_question, status, "
                  "started_at, source_run_id) VALUES (:run_id, :session_id, :case_index, :case_id, "
                  ":research_question, 'in_progress', :now, :source_run_id)", run)

    def session_by_token_hash(self, token_hash: str) -> dict[str, Any] | None:
        with self._tx() as c:
            return _row(c.execute("SELECT * FROM sessions WHERE token_hash = ?", (token_hash,)).fetchone())

    def reset_session(self, session_id: str, now: str) -> None:
        """Verwirft eine laufende Session (Status `reset`); Läufe, Schritte und Bewertungen bleiben gespeichert."""
        with self._tx() as c:
            c.execute("UPDATE sessions SET status = 'reset', updated_at = ? WHERE session_id = ? AND status = 'active'",
                      (now, session_id))

    def participant_exists(self, participant_id: str) -> bool:
        with self._tx() as c:
            return c.execute("SELECT 1 FROM sessions WHERE participant_id = ?", (participant_id,)).fetchone() is not None

    # ------------------------------------------------------------------ Läufe und Schritte
    def run(self, session_id: str, case_index: int) -> dict[str, Any] | None:
        with self._tx() as c:
            return _row(c.execute("SELECT * FROM case_runs WHERE session_id = ? AND case_index = ?",
                                  (session_id, case_index)).fetchone())

    def add_steps(self, run_id: str, steps: list[dict[str, Any]]) -> list[int]:
        """Schreibt einen oder mehrere Schritte atomar; `seq` wird je Lauf fortlaufend vergeben."""
        ids: list[int] = []
        with self._tx() as c:
            seq = c.execute("SELECT COALESCE(MAX(seq), 0) FROM workflow_steps WHERE run_id = ?", (run_id,)).fetchone()[0]
            for s in steps:
                seq += 1
                cur = c.execute(
                    "INSERT INTO workflow_steps (run_id, seq, step_key, status, started_at, finished_at, payload_json) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (run_id, seq, s["step_key"], s["status"], s["started_at"], s["finished_at"],
                     json.dumps(s["payload"], ensure_ascii=False)))
                ids.append(int(cur.lastrowid))
        return ids

    def latest_step(self, run_id: str, step_key: str) -> dict[str, Any] | None:
        """Jüngster erfolgreicher Schritt dieser Art (Nutzdaten als Dict unter `payload`)."""
        with self._tx() as c:
            row = c.execute("SELECT * FROM workflow_steps WHERE run_id = ? AND step_key = ? AND status = 'ok' "
                            "ORDER BY step_id DESC LIMIT 1", (run_id, step_key)).fetchone()
        return _decode(row)

    # ------------------------------------------------------------------ Entwürfe (unvollständige Antworten)
    def save_draft(self, run_id: str, answers: dict[str, Any], now: str) -> bool:
        """Überschreibt den Entwurf des Laufs; nach der Bewertung wird nichts mehr gespeichert (False)."""
        with self._tx() as c:
            if c.execute("SELECT 1 FROM ratings WHERE run_id = ?", (run_id,)).fetchone():
                return False
            c.execute("INSERT INTO rating_drafts (run_id, answers_json, updated_at) VALUES (?, ?, ?) "
                      "ON CONFLICT(run_id) DO UPDATE SET answers_json = excluded.answers_json, "
                      "updated_at = excluded.updated_at", (run_id, json.dumps(answers, ensure_ascii=False), now))
        return True

    def draft(self, run_id: str) -> dict[str, Any] | None:
        with self._tx() as c:
            row = c.execute("SELECT answers_json FROM rating_drafts WHERE run_id = ?", (run_id,)).fetchone()
        return json.loads(row["answers_json"]) if row else None

    # ------------------------------------------------------------------ Bewertung
    def submit_rating(self, *, session: dict[str, Any], run: dict[str, Any], answers: dict[str, Any],
                      questionnaire_version: int, next_case: dict[str, Any] | None, now: str) -> bool:
        """Speichert die Bewertung, schließt den Lauf ab und rückt die Session vor, alles in einer Transaktion.

        Gibt `False` zurück, wenn für den Lauf bereits eine Bewertung existiert (idempotent, nichts wird geändert).
        """
        with self._tx() as c:
            if c.execute("SELECT 1 FROM ratings WHERE run_id = ?", (run["run_id"],)).fetchone():
                return False
            step = c.execute("SELECT step_id FROM workflow_steps WHERE run_id = ? AND step_key = 'recommendation' "
                             "AND status = 'ok' ORDER BY step_id DESC LIMIT 1", (run["run_id"],)).fetchone()
            cols = ", ".join(ANSWER_COLUMNS)
            marks = ", ".join("?" for _ in ANSWER_COLUMNS)
            c.execute(f"INSERT INTO ratings (run_id, session_id, case_id, recommendation_step_id, questionnaire_version, "
                      f"{cols}, submitted_at) VALUES (?, ?, ?, ?, ?, {marks}, ?)",
                      (run["run_id"], session["session_id"], run["case_id"], step["step_id"] if step else None,
                       questionnaire_version, *(answers[k] for k in ANSWER_COLUMNS), now))
            c.execute("UPDATE case_runs SET status = 'completed', completed_at = ? WHERE run_id = ?", (now, run["run_id"]))
            c.execute("DELETE FROM rating_drafts WHERE run_id = ?", (run["run_id"],))
            if next_case is None:
                c.execute("UPDATE sessions SET status = 'completed', completed_at = ?, updated_at = ? WHERE session_id = ?",
                          (now, now, session["session_id"]))
            else:
                c.execute("UPDATE sessions SET current_case_index = ?, current_case_id = ?, updated_at = ? "
                          "WHERE session_id = ?", (next_case["case_index"], next_case["case_id"], now, session["session_id"]))
                self._insert_run(c, next_case)
        return True

    def rating_for_run(self, run_id: str) -> dict[str, Any] | None:
        with self._tx() as c:
            return _row(c.execute("SELECT * FROM ratings WHERE run_id = ?", (run_id,)).fetchone())

    def snapshot(self) -> bytes:
        """Konsistentes Abbild der gesamten Datenbank (SQLite-Backup-API), z. B. für die Sicherung in Vercel Blob."""
        source = sqlite3.connect(self.path, timeout=15)
        target = sqlite3.connect(":memory:")
        try:
            source.backup(target)
            return target.serialize()
        finally:
            target.close()
            source.close()

    # ------------------------------------------------------------------ Lesen für Zustand und Export
    def session_overview(self, session_id: str) -> list[dict[str, Any]]:
        """Läufe der Session mit Bewertung (für die Übersicht der abgeschlossenen Fälle)."""
        with self._tx() as c:
            rows = c.execute("SELECT r.case_index, r.research_question, r.status, r.completed_at, "
                             "t.q2_overall AS q2_overall FROM case_runs r LEFT JOIN ratings t ON t.run_id = r.run_id "
                             "WHERE r.session_id = ? ORDER BY r.case_index", (session_id,)).fetchall()
        return [dict(r) for r in rows]

    def export_all(self) -> dict[str, list[dict[str, Any]]]:
        with self._tx() as c:
            sessions = [dict(r) for r in c.execute("SELECT session_id, participant_id, status, current_case_index, "
                                                   "workflow_version, questionnaire_version, config_json, "
                                                   "final_version, started_at, updated_at, completed_at "
                                                   "FROM sessions ORDER BY rowid")]
            runs = [dict(r) for r in c.execute("SELECT * FROM case_runs ORDER BY session_id, case_index")]
            steps = [_decode(r) for r in c.execute("SELECT * FROM workflow_steps ORDER BY run_id, seq")]
            ratings = [dict(r) for r in c.execute("SELECT * FROM ratings ORDER BY rating_id")]
            drafts = [{"run_id": r["run_id"], "answers": json.loads(r["answers_json"]), "updated_at": r["updated_at"]}
                      for r in c.execute("SELECT * FROM rating_drafts")]
        return {"sessions": sessions, "runs": runs, "steps": steps, "ratings": ratings, "drafts": drafts}

    # ------------------------------------------------------------------ DEV-Aufzeichnungen
    def create_recording(self, *, case_id: str, question: str, workflow_version: str, configuration: dict[str, Any],
                         first_step: dict[str, Any], now: str) -> dict[str, Any]:
        """Legt einen neuen Durchlauf an (nächste Laufnummer des Falls, nie Überschreiben) samt erstem Schritt."""
        recording_id = uuid.uuid4().hex
        with self._tx() as c:
            number = c.execute("SELECT COALESCE(MAX(run_number), 0) + 1 FROM recordings WHERE case_id = ?",
                               (case_id,)).fetchone()[0]
            c.execute("INSERT INTO recordings (recording_id, case_id, run_number, research_question, "
                      "workflow_version, configuration_json, status, approval, created_at, updated_at) "
                      "VALUES (?, ?, ?, ?, ?, ?, 'in_progress', 'draft', ?, ?)",
                      (recording_id, case_id, number, question, workflow_version,
                       json.dumps(configuration, ensure_ascii=False), now, now))
            self._insert_recording_step(c, recording_id, 1, first_step)
        return self.recording(recording_id) or {}

    @staticmethod
    def _insert_recording_step(c: sqlite3.Connection, recording_id: str, seq: int, step: dict[str, Any]) -> None:
        c.execute("INSERT INTO recording_steps (recording_id, seq, step_id, status, started_at, completed_at, "
                  "document_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
                  (recording_id, seq, step["step_id"], step["status"], step["started_at"], step["completed_at"],
                   json.dumps(step, ensure_ascii=False)))

    def add_recording_steps(self, recording_id: str, steps: list[dict[str, Any]], *, status: str | None,
                            now: str) -> None:
        """Schreibt Schritt-Dokumente und ggf. den neuen Status des Durchlaufs atomar (nur bei Entwürfen möglich)."""
        with self._tx() as c:
            seq = c.execute("SELECT COALESCE(MAX(seq), 0) FROM recording_steps WHERE recording_id = ?",
                            (recording_id,)).fetchone()[0]
            try:
                for step in steps:
                    seq += 1
                    self._insert_recording_step(c, recording_id, seq, step)
                if status:
                    c.execute("UPDATE recordings SET status = ?, updated_at = ?, "
                              "completed_at = CASE WHEN ? = 'completed' THEN ? ELSE completed_at END "
                              "WHERE recording_id = ?", (status, now, status, now, recording_id))
            except sqlite3.IntegrityError as exc:  # Trigger: freigegeben/verworfen
                raise ExpertConflictError("Der Durchlauf ist nicht mehr veränderbar.") from exc

    def recording(self, recording_id: str) -> dict[str, Any] | None:
        with self._tx() as c:
            row = c.execute("SELECT * FROM recordings WHERE recording_id = ?", (recording_id,)).fetchone()
        return _decode_recording(row)

    def recordings(self, case_id: str | None = None) -> list[dict[str, Any]]:
        with self._tx() as c:
            rows = c.execute("SELECT * FROM recordings WHERE (? IS NULL OR case_id = ?) "
                             "ORDER BY case_id, run_number", (case_id, case_id)).fetchall()
        return [_decode_recording(r) for r in rows]

    def recording_steps(self, recording_id: str) -> list[dict[str, Any]]:
        """Alle Schritt-Dokumente (auch fehlgeschlagene Versuche) in Speicherreihenfolge."""
        with self._tx() as c:
            rows = c.execute("SELECT seq, document_json FROM recording_steps WHERE recording_id = ? ORDER BY seq",
                             (recording_id,)).fetchall()
        return [{**json.loads(r["document_json"]), "seq": r["seq"]} for r in rows]

    def approve_recording(self, recording_id: str, required_steps: tuple[str, ...], now: str) -> None:
        """Gibt einen vollständig abgeschlossenen Entwurf frei (danach unveränderlich). Prüfung und Änderung atomar."""
        with self._tx() as c:
            row = c.execute("SELECT status, approval FROM recordings WHERE recording_id = ?", (recording_id,)).fetchone()
            if row is None:
                raise ExpertConflictError("Der Durchlauf existiert nicht.")
            if row["approval"] != "draft":
                raise ExpertConflictError("Der Durchlauf ist bereits freigegeben oder verworfen.")
            done = {r["step_id"] for r in c.execute(
                "SELECT step_id FROM recording_steps WHERE recording_id = ? AND status = 'ok'", (recording_id,))}
            if row["status"] != "completed" or not set(required_steps) <= done:
                raise ExpertConflictError("Unvollständige Durchläufe können nicht für FINAL freigegeben werden.")
            c.execute("UPDATE recordings SET approval = 'approved', approved_at = ?, updated_at = ? "
                      "WHERE recording_id = ?", (now, now, recording_id))

    def discard_recording(self, recording_id: str, now: str) -> None:
        with self._tx() as c:
            row = c.execute("SELECT approval FROM recordings WHERE recording_id = ?", (recording_id,)).fetchone()
            if row is None:
                raise ExpertConflictError("Der Durchlauf existiert nicht.")
            if row["approval"] == "approved":
                raise ExpertConflictError("Freigegebene Durchläufe können nicht verworfen werden.")
            c.execute("UPDATE recordings SET approval = 'discarded', discarded_at = ?, updated_at = ? "
                      "WHERE recording_id = ?", (now, now, recording_id))

    # ------------------------------------------------------------------ FINAL-Versionen
    def insert_final_version(self, *, version: int | None, label: str, content_hash: str,
                             cases: list[dict[str, Any]], now: str) -> int:
        """Legt eine unveränderliche Version an (`version=None`: nächste Nummer). Gibt die Versionsnummer zurück."""
        with self._tx() as c:
            number = version or c.execute("SELECT COALESCE(MAX(version), 0) + 1 FROM final_versions").fetchone()[0]
            c.execute("INSERT INTO final_versions (version, label, created_at, content_hash, case_count) "
                      "VALUES (?, ?, ?, ?, ?)", (number, label, now, content_hash, len(cases)))
            for position, case in enumerate(cases, start=1):
                c.execute("INSERT INTO final_version_cases (version, position, case_id, run_id, content_hash, "
                          "recording_json) VALUES (?, ?, ?, ?, ?, ?)",
                          (number, position, case["case_id"], case["run_id"], case["content_hash"],
                           json.dumps(case["recording"], ensure_ascii=False)))
        return int(number)

    def final_versions(self) -> list[dict[str, Any]]:
        with self._tx() as c:
            rows = c.execute("SELECT * FROM final_versions ORDER BY version").fetchall()
            out = []
            for r in rows:
                cases = c.execute("SELECT position, case_id, run_id, content_hash FROM final_version_cases "
                                  "WHERE version = ? ORDER BY position", (r["version"],)).fetchall()
                out.append({**dict(r), "cases": [dict(x) for x in cases]})
        return out

    def final_version(self, version: int) -> dict[str, Any] | None:
        return next((v for v in self.final_versions() if v["version"] == version), None)

    def latest_final_version(self) -> int | None:
        with self._tx() as c:
            return c.execute("SELECT MAX(version) FROM final_versions").fetchone()[0]

    def final_cases(self, version: int) -> list[dict[str, Any]]:
        """Fälle einer FINAL-Version in Reihenfolge (Position, Fall-ID, Run, Forschungsfrage)."""
        with self._tx() as c:
            rows = c.execute("SELECT position, case_id, run_id, content_hash, recording_json FROM final_version_cases "
                             "WHERE version = ? ORDER BY position", (version,)).fetchall()
        return [{"position": r["position"], "case_id": r["case_id"], "run_id": r["run_id"],
                 "content_hash": r["content_hash"],
                 "question": json.loads(r["recording_json"])["research_question"]} for r in rows]

    def final_recording(self, version: int, position: int) -> dict[str, Any] | None:
        """Unveränderliche Aufzeichnung (vollständiges JSON-Dokument) eines Falls einer FINAL-Version."""
        with self._tx() as c:
            row = c.execute("SELECT recording_json FROM final_version_cases WHERE version = ? AND position = ?",
                            (version, position)).fetchone()
        return json.loads(row["recording_json"]) if row else None


def _decode(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row)
    d["payload"] = json.loads(d.pop("payload_json"))
    return d


def _decode_recording(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row)
    d["configuration"] = json.loads(d.pop("configuration_json"))
    return d


def _statements(script: str | list[str]) -> list[str]:
    """Zerlegt ein Schema-Skript in einzelne Anweisungen, damit die Migration in derselben Transaktion läuft."""
    if isinstance(script, list):
        return script
    return [s.strip() for s in script.split(";") if s.strip()]
