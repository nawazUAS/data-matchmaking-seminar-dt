"""FINAL-Modus des Expertentests: Sessions, Wiedergabe freigegebener Aufzeichnungen, Fragebogen, Export.

Experten sehen eine standardisierte Simulation: Die Schritte 1–6 stammen aus einer freigegebenen, unveränderlichen
DEV-Aufzeichnung (FINAL-Version) und werden nur wiedergegeben; es laufen weder LLM noch Embeddings, Suche oder
Kombination. Dieser Dienst speichert, was abgespielt wurde (Schritte je Lauf), und den Fragebogen (auch als Entwurf).
Die Session wird über einen zufälligen Token im HttpOnly-Cookie identifiziert; in der Datenbank steht nur dessen Hash.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import secrets
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import MIN_ADMIN_TOKEN_LENGTH, Settings  # noqa: F401 – MIN_ADMIN_TOKEN_LENGTH bleibt hier importierbar
from ..models.requirements import RequirementProfile
from ..models.results import RecommendationResponse
from .blob_sync import BlobBackup
from .cases import ExpertAccessError, ExpertCase, ExpertConflictError, ExpertTestError
from .final_versions import import_version_files
from .questionnaire import OPTION_LABELS, QUESTIONNAIRE, QUESTIONNAIRE_VERSION, RatingSubmission
from .recording import step_of
from .store import ANSWER_COLUMNS, ExpertStore
from .workflow import (  # noqa: F401 – Re-Exporte für bestehende Importe
    ANALYSIS_METHOD, FIXED_FILTERS, FIXED_OPTIONS, SEARCH_METHOD, STEP_CONFIRMATION, STEP_REQUIREMENTS, STEP_RESULT,
    STEP_SEARCH, STEP_COMBINATION, WORKFLOW_VERSION, admin_token_ok, now_iso,
)

log = logging.getLogger("matchmaking.expert")

COOKIE_NAME = "expert_session"
MAX_COMMENT_CHARS = 4000


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class RunContext:
    """Aktueller Fall einer Session: Session-Zeile, Fall und Lauf-Zeile."""

    session: dict[str, Any]
    case: ExpertCase
    run: dict[str, Any]


class ExpertTestService:
    def __init__(self, settings: Settings, store: ExpertStore, runtime: dict[str, Any],
                 backup: BlobBackup | None = None) -> None:
        self.settings = settings
        self.backup = backup
        self.store = store
        self.runtime = runtime
        self._cases_by_version: dict[int, list[ExpertCase]] = {}

    # ------------------------------------------------------------------ Fälle der FINAL-Version
    def cases_of(self, version: int | None) -> list[ExpertCase]:
        """Fälle einer veröffentlichten Version (unveränderlich, daher gecacht); ohne Version (Altdaten) leer."""
        if version is None:
            return []
        if version not in self._cases_by_version:
            self._cases_by_version[version] = [ExpertCase(c["case_id"], c["position"], c["question"])
                                               for c in self.store.final_cases(version)]
        return self._cases_by_version[version]

    def recorded(self, ctx: "RunContext") -> dict[str, Any]:
        """Freigegebene Aufzeichnung des aktuellen Falls (vollständiges Dokument der FINAL-Version)."""
        doc = self.store.final_recording(ctx.session["final_version"], ctx.case.order)
        if doc is None:
            raise ExpertTestError("Die Aufzeichnung des aktuellen Testfalls ist nicht vorhanden.")
        return doc

    # ------------------------------------------------------------------ Sessions
    def find_session(self, token: str | None) -> dict[str, Any] | None:
        if not token:
            return None
        session = self.store.session_by_token_hash(_hash(token))
        return None if session is None or session["status"] == "reset" else session

    def start_session(self, token: str | None, restart: bool = False) -> tuple[str | None, dict[str, Any]]:
        """Liefert `(neuer_token | None, state)`.

        Eine bestehende Session wird (auch unvollständig) fortgesetzt, und zwar auf ihrer FINAL-Version. Ein Neustart
        (`restart`) ist nur nach abgeschlossenem Test möglich.
        """
        existing = self.find_session(token)
        if existing is not None and not (restart and existing["status"] == "completed"):
            return None, self.state(existing)
        return self._create_session()

    def reset(self, token: str | None) -> tuple[str, dict[str, Any]]:
        """Verwirft den laufenden Durchlauf (bleibt als `reset` gespeichert) und beginnt neu bei Fall 1."""
        existing = self.find_session(token)
        if existing is None:
            raise ExpertAccessError("Keine gültige Testsession.")
        self.store.reset_session(existing["session_id"], now_iso())
        new_token, state = self._create_session()
        self._backup_now()
        return new_token, state

    def _create_session(self) -> tuple[str, dict[str, Any]]:
        version = self.store.latest_final_version()
        cases = self.cases_of(version)
        if version is None or not cases:
            raise ExpertConflictError("Derzeit ist keine FINAL-Evaluation veröffentlicht.")
        new_token = secrets.token_urlsafe(32)
        participant = self._new_participant_id()
        first = cases[0]
        now = now_iso()
        session_id = uuid.uuid4().hex
        self.store.create_session(
            session={"session_id": session_id, "participant_id": participant, "token_hash": _hash(new_token),
                     "current_case_index": first.order, "current_case_id": first.case_id,
                     "workflow_version": WORKFLOW_VERSION, "questionnaire_version": QUESTIONNAIRE_VERSION,
                     "config_json": json.dumps(self._config(), ensure_ascii=False), "final_version": version,
                     "now": now},
            first_run=self._run_row(session_id, version, first, now))
        created = self.find_session(new_token)
        assert created is not None
        return new_token, self.state(created)

    def _new_participant_id(self) -> str:
        while True:
            candidate = "P-" + secrets.token_hex(3).upper()
            if not self.store.participant_exists(candidate):
                return candidate

    def _config(self) -> dict[str, Any]:
        return {"mode": "final_simulation", "analysis_method": ANALYSIS_METHOD, "search_method": SEARCH_METHOD,
                **self.runtime}

    def _run_row(self, session_id: str, version: int, case: ExpertCase, now: str) -> dict[str, Any]:
        recording = self.store.final_recording(version, case.order) or {}
        return {"run_id": uuid.uuid4().hex, "session_id": session_id, "case_index": case.order,
                "case_id": case.case_id, "research_question": case.question, "now": now,
                "source_run_id": recording.get("run_id")}

    def require_run(self, token: str | None) -> RunContext:
        """Aktueller Fall der Session des Tokens; ohne gültige oder mit abgeschlossener Session ein Fehler."""
        session = self.find_session(token)
        if session is None:
            raise ExpertAccessError("Keine gültige Testsession.")
        if session["status"] != "active":
            raise ExpertConflictError("Der Expertentest ist bereits abgeschlossen.")
        case = self.cases_of(session["final_version"])[session["current_case_index"] - 1]
        run = self.store.run(session["session_id"], case.order)
        if run is None:
            raise ExpertTestError("Der aktuelle Testfall ist nicht vorhanden.")
        return RunContext(session, case, run)

    # ------------------------------------------------------------------ Zustand für das Frontend
    def state(self, session: dict[str, Any] | None) -> dict[str, Any]:
        """Zustand ohne Fall- und Session-ID (die bleiben intern und erscheinen nur im Admin-Export)."""
        base: dict[str, Any] = {"questionnaire": QUESTIONNAIRE, "total": 0, "session": None,
                                "current": None, "completed": []}
        if session is None:
            return base
        overview = self.store.session_overview(session["session_id"])
        base["total"] = len(self.cases_of(session["final_version"])) or len(overview)
        base["session"] = {"participant_id": session["participant_id"], "status": session["status"]}
        base["completed"] = [
            {"case_index": r["case_index"], "question": r["research_question"],
             "q2_overall": r["q2_overall"], "q2_label": OPTION_LABELS["q2_overall"].get(r["q2_overall"], "")}
            for r in overview if r["status"] == "completed"]
        if session["status"] == "active":
            base["current"] = self._progress(session, base["total"])
        return base

    def _progress(self, session: dict[str, Any], total: int) -> dict[str, Any]:
        case = self.cases_of(session["final_version"])[session["current_case_index"] - 1]
        run = self.store.run(session["session_id"], case.order)
        profile = result = draft = None
        phase = "start"
        if run is not None:
            confirmed = self.store.latest_step(run["run_id"], "requirements_confirmed")
            derived = self.store.latest_step(run["run_id"], "requirements_derived")
            result = self._restore_result(run["run_id"])
            if confirmed is not None:
                profile = confirmed["payload"]["profile"]
            elif derived is not None:
                profile = derived["payload"]
            phase = "recommendation" if result is not None else ("profile" if profile is not None else "start")
            draft = self.store.draft(run["run_id"])
        return {"case_index": case.order, "total": total, "question": case.question, "phase": phase,
                "profile": profile, "result": result, "draft": draft}

    def _restore_result(self, run_id: str) -> dict[str, Any] | None:
        step = self.store.latest_step(run_id, "recommendation")
        return step["payload"] if step is not None else None

    def stored_result(self, ctx: RunContext) -> dict[str, Any] | None:
        return self._restore_result(ctx.run["run_id"])

    def stored_profile(self, ctx: RunContext) -> dict[str, Any] | None:
        step = self.store.latest_step(ctx.run["run_id"], "requirements_derived")
        return step["payload"] if step is not None else None

    # ------------------------------------------------------------------ Wiedergabe speichern
    def record_replayed_derivation(self, ctx: RunContext, doc: dict[str, Any], started_at: str) -> RequirementProfile:
        """Speichert das abgespielte Profil samt Vorschau-Ereignissen; gibt das (validierte) Profil zurück."""
        step = step_of(doc, STEP_REQUIREMENTS)
        profile = RequirementProfile.model_validate(step["output"]["profile"])
        previews = [{"at": e["at"], "type": e["type"], "data": e["data"]} for e in step["events"] if e["type"] == "preview"]
        finished = now_iso()
        self.store.add_steps(ctx.run["run_id"], [
            {"step_key": "requirements_stream", "status": "ok", "started_at": started_at, "finished_at": finished,
             "payload": {"events": previews}},
            {"step_key": "requirements_derived", "status": "ok", "started_at": started_at, "finished_at": finished,
             "payload": profile.model_dump(mode="json")}])
        return profile

    def record_replayed_result(self, ctx: RunContext, doc: dict[str, Any], started_at: str) -> RecommendationResponse:
        """Speichert die abgespielten Schritte 3–6 (Inhalt der Aufzeichnung) und gibt das Ergebnis zurück."""
        confirmed = step_of(doc, STEP_CONFIRMATION)["output"]
        search = step_of(doc, STEP_SEARCH)["output"]
        combos = step_of(doc, STEP_COMBINATION)["output"]
        full = step_of(doc, STEP_RESULT)["output"]["response"]
        response = RecommendationResponse.model_validate(full)
        payloads = [
            ("requirements_confirmed", confirmed),
            ("search", {k: search[k] for k in ("search_mode", "query_terms", "datasets", "excluded", "notices")}),
            ("combinations", {"primary_recommendation": combos["primary_recommendation"],
                              "alternatives": combos["alternatives"]}),
            ("recommendation", response.model_dump(mode="json")),
        ]
        finished = now_iso()
        self.store.add_steps(ctx.run["run_id"], [
            {"step_key": key, "status": "ok", "started_at": started_at, "finished_at": finished, "payload": payload}
            for key, payload in payloads])
        return response

    def record_error(self, ctx: RunContext, step_key: str, started_at: str) -> None:
        """Hält einen fehlgeschlagenen Schritt fest (ohne Fehlerdetails); darf den Fehlerpfad nie selbst abbrechen."""
        try:
            self.store.add_steps(ctx.run["run_id"], [
                {"step_key": step_key, "status": "error", "started_at": started_at, "finished_at": now_iso(),
                 "payload": {"error": "Der Schritt ist fehlgeschlagen."}}])
        except Exception:  # noqa: BLE001 – Fehlerpfad, Ursache nur im Log
            log.error("Fehlgeschlagener Schritt konnte nicht gespeichert werden", exc_info=True)

    # ------------------------------------------------------------------ Entwurf des Fragebogens
    def save_draft(self, token: str | None, case_index: int, answers: dict[str, Any]) -> dict[str, Any]:
        """Speichert unvollständige Antworten des aktuellen Falls (überschreibt den vorigen Entwurf)."""
        ctx = self.require_run(token)
        if case_index != ctx.session["current_case_index"]:
            raise ExpertConflictError("Der Entwurf gehört nicht zum aktuellen Testfall.")
        if self.store.latest_step(ctx.run["run_id"], "recommendation") is None:
            raise ExpertConflictError("Antworten können erst gespeichert werden, wenn die Empfehlung vorliegt.")
        clean: dict[str, str | None] = {}
        for key, value in answers.items():
            if key not in ANSWER_COLUMNS:
                raise ValueError("Unbekannte Antwort.")
            if value is None or value == "":
                continue
            if key == "q7_comment":
                if not isinstance(value, str) or len(value) > MAX_COMMENT_CHARS:
                    raise ValueError("Ungültige Antwort.")
            else:
                allowed = OPTION_LABELS["q3_dimensions" if key.startswith("q3_") else key]
                if value not in allowed:
                    raise ValueError("Ungültige Antwort.")
            clean[key] = value
        self.store.save_draft(ctx.run["run_id"], clean, now_iso())
        return {"saved": True}

    # ------------------------------------------------------------------ Bewertung
    def submit_rating(self, token: str | None, submission: RatingSubmission) -> dict[str, Any]:
        """Speichert die Bewertung und startet den nächsten Fall; gibt den neuen Zustand zurück.

        Wiederholte Übermittlung eines bereits bewerteten Falls ändert nichts (idempotent).
        """
        session = self.find_session(token)
        if session is None:
            raise ExpertAccessError("Keine gültige Testsession.")
        current = session["current_case_index"]
        if session["status"] == "completed" or submission.case_index < current:
            return self.state(session)
        if submission.case_index != current:
            raise ExpertConflictError("Die Bewertung gehört nicht zum aktuellen Testfall.")
        ctx = self.require_run(token)
        if self.store.latest_step(ctx.run["run_id"], "recommendation") is None:
            raise ExpertConflictError("Bewertet werden kann erst, wenn die Empfehlung vorliegt.")
        now = now_iso()
        cases = self.cases_of(session["final_version"])
        following = None
        if current < len(cases):
            following = self._run_row(session["session_id"], session["final_version"], cases[current], now)
        stored = self.store.submit_rating(session=session, run=ctx.run, answers=submission.answers(),
                                          questionnaire_version=QUESTIONNAIRE_VERSION, next_case=following, now=now)
        if stored:
            self._backup_now()
        refreshed = self.find_session(token)
        assert refreshed is not None
        return self.state(refreshed)

    def _backup_now(self, *, only_if_absent: bool = False) -> None:
        """Sichert die Datenbank in Vercel Blob (falls aktiviert); Fehler werden nur geloggt.

        `only_if_absent`: nur anlegen, wenn im Blob noch nichts liegt (Start), sonst überschreiben (je Bewertung).
        """
        if self.backup is None:
            return
        try:
            data = self.store.snapshot()
        except Exception:  # noqa: BLE001
            log.error("Abbild der Expertentest-Datenbank konnte nicht erstellt werden", exc_info=True)
            return
        if only_if_absent:
            self.backup.create_if_absent(data)
        else:
            self.backup.upload(data)

    # ------------------------------------------------------------------ Export (nur mit Admin-Token)
    def admin_allowed(self, supplied: str | None) -> bool:
        return admin_token_ok(self.settings.expert_admin_token, supplied)

    def admin_sessions(self) -> list[dict[str, Any]]:
        """Übersicht der Sessions mit Fortschritt und Bewertungen (pseudonymisierte Teilnehmer-ID)."""
        data = self.store.export_all()
        ratings = {r["run_id"]: r for r in data["ratings"]}
        out = []
        for s in data["sessions"]:
            runs = [r for r in data["runs"] if r["session_id"] == s["session_id"]]
            total = len(self.cases_of(s["final_version"])) or len(runs)
            out.append({
                "participant_id": s["participant_id"], "session_id": s["session_id"], "status": s["status"],
                "final_version": s["final_version"], "current_case_index": s["current_case_index"],
                "completed_cases": sum(1 for r in runs if r["status"] == "completed"), "total_cases": total,
                "started_at": s["started_at"], "updated_at": s["updated_at"], "completed_at": s["completed_at"],
                "cases": [{"case_index": r["case_index"], "run_status": r["status"],
                           "dev_run_id": r["source_run_id"],
                           "q2_overall": (ratings.get(r["run_id"]) or {}).get("q2_overall"),
                           "q6_confidence": (ratings.get(r["run_id"]) or {}).get("q6_confidence")} for r in runs]})
        return out

    def export_json(self) -> dict[str, Any]:
        data = self.store.export_all()
        steps_by_run: dict[str, list[dict[str, Any]]] = {}
        for step in data["steps"]:
            steps_by_run.setdefault(step["run_id"], []).append(
                {k: step[k] for k in ("seq", "step_key", "status", "started_at", "finished_at", "payload")})
        ratings = {r["run_id"]: r for r in data["ratings"]}
        runs_by_session: dict[str, list[dict[str, Any]]] = {}
        for run in data["runs"]:
            rating = ratings.get(run["run_id"])
            runs_by_session.setdefault(run["session_id"], []).append({
                "case_index": run["case_index"], "case_id": run["case_id"], "dev_run_id": run["source_run_id"],
                "research_question": run["research_question"], "status": run["status"],
                "started_at": run["started_at"], "completed_at": run["completed_at"],
                "steps": steps_by_run.get(run["run_id"], []),
                "rating": None if rating is None else {
                    **{k: rating[k] for k in ANSWER_COLUMNS}, "submitted_at": rating["submitted_at"],
                    "questionnaire_version": rating["questionnaire_version"],
                    "recommendation_step_id": rating["recommendation_step_id"]}})
        sessions = []
        for s in data["sessions"]:
            sessions.append({**{k: v for k, v in s.items() if k != "config_json"},
                             "config": json.loads(s["config_json"]), "runs": runs_by_session.get(s["session_id"], [])})
        drafts = {d["run_id"]: d for d in data["drafts"]}
        run_ids = {(r["session_id"], r["case_index"]): r["run_id"] for r in data["runs"]}
        for session in sessions:
            for run in session["runs"]:
                draft = drafts.get(run_ids.get((session["session_id"], run["case_index"]), ""))
                run["draft"] = None if draft is None else {"answers": draft["answers"], "updated_at": draft["updated_at"]}
        return {"exported_at": now_iso(), "questionnaire": QUESTIONNAIRE, "sessions": sessions}

    def export_csv(self) -> str:
        """Eine Zeile je Fall und Session (Bewertungsspalten leer, solange nicht bewertet)."""
        data = self.store.export_all()
        sessions = {s["session_id"]: s for s in data["sessions"]}
        ratings = {r["run_id"]: r for r in data["ratings"]}
        header = ["participant_id", "session_id", "session_status", "final_version", "case_index", "case_id", "dev_run_id",
                  "research_question",
                  "run_status", "workflow_version", "questionnaire_version", "started_at", "completed_at",
                  "submitted_at", *ANSWER_COLUMNS]
        out = io.StringIO()
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(header)
        for run in data["runs"]:
            session = sessions[run["session_id"]]
            rating = ratings.get(run["run_id"]) or {}
            writer.writerow(self._csv_row(session, run, rating))
        return out.getvalue()

    def _csv_row(self, session: dict[str, Any], run: dict[str, Any], rating: dict[str, Any]) -> list[str]:
        cells = [session["participant_id"], session["session_id"], session["status"], session["final_version"],
                 run["case_index"], run["case_id"], run["source_run_id"], run["research_question"], run["status"], session["workflow_version"],
                 session["questionnaire_version"], run["started_at"], run["completed_at"],
                 rating.get("submitted_at"), *(rating.get(k) for k in ANSWER_COLUMNS)]
        return [self._csv_cell(c) for c in cells]

    @staticmethod
    def _csv_cell(value: Any) -> str:
        """Schützt vor Formel-Injektion in Tabellenkalkulationen (Freitext der Experten)."""
        text = "" if value is None else str(value)
        return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def build_store(settings: Settings) -> ExpertStore:
    """Datenbank des Expertentests (optional zuvor aus Vercel Blob wiederhergestellt, falls sie fehlt)."""
    if settings.expert_blob_enabled:
        backup = BlobBackup(access=settings.expert_blob_access, pathname=settings.expert_blob_pathname)
        backup.restore_if_missing(Path(settings.expert_test_db_path))
    return ExpertStore(settings.expert_test_db_path)


def build_expert_service(settings: Settings, *, llm_configured: bool,
                         semantic_search_configured: bool) -> ExpertTestService:
    backup = None
    if settings.expert_blob_enabled:
        backup = BlobBackup(access=settings.expert_blob_access, pathname=settings.expert_blob_pathname)
    store = build_store(settings)
    import_version_files(store, settings.expert_final_dir)
    service = ExpertTestService(settings, store, {"llm_configured": llm_configured,
                                                  "semantic_search_configured": semantic_search_configured}, backup)
    service._backup_now(only_if_absent=True)  # liegt im Blob noch nichts, wird die Sicherung sofort angelegt
    return service
