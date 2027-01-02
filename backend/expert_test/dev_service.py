"""DEV-Modus: Aufzeichnung realer Workflow-Durchläufe für die Ground-Truth-Fälle, Freigabe und FINAL-Zusammenstellung.

Der Workflow selbst (Analyse, Suche, Kombination) wird von den bestehenden Diensten ausgeführt; dieser Dienst legt
Durchläufe an, schreibt jeden Schritt unmittelbar nach Abschluss in die Datenbank und verwaltet Freigabe
(danach unveränderlich), Verwerfen und die Veröffentlichung versionierter FINAL-Evaluationen.
Alle Funktionen sind nur mit Administrator-Token erreichbar (siehe `backend.api.expert_dev_routes`).
"""

from __future__ import annotations

import logging
from typing import Any

from ..config import Settings
from ..models.requirements import RequirementProfile
from ..models.results import RecommendationResponse
from ..services.research_analyzer import ResearchAnalyzer
from .cases import ExpertCase, ExpertConflictError, load_cases
from .final_versions import version_document, version_hash, write_version_file
from .recording import (
    EventLog, RecordingBackend, assemble_document, confirmation_step, error_step, llm_info, question_step,
    requirements_step, result_steps, step_of, summary_of,
)
from .store import ExpertStore
from .workflow import (
    ANALYSIS_METHOD, FIXED_FILTERS, FIXED_OPTIONS, SEARCH_METHOD, STEP_CONFIRMATION, STEP_IDS, STEP_REQUIREMENTS,
    STEP_RESULT, WORKFLOW_VERSION, admin_token_ok, now_iso, now_iso_ms,
)

log = logging.getLogger("matchmaking.expert")


class DevRecordingService:
    def __init__(self, settings: Settings, cases: list[ExpertCase], store: ExpertStore,
                 runtime: dict[str, Any]) -> None:
        self.settings = settings
        self.cases = cases
        self.store = store
        self.runtime = runtime

    # ------------------------------------------------------------------ Zugang
    def admin_allowed(self, supplied: str | None) -> bool:
        return admin_token_ok(self.settings.expert_admin_token, supplied)

    def _config(self) -> dict[str, Any]:
        return {"analysis_method": ANALYSIS_METHOD, "search_method": SEARCH_METHOD,
                "openai_model": self.settings.openai_model, "embedding_model": self.settings.embedding_model,
                "filters": FIXED_FILTERS.model_dump(mode="json"), "options": FIXED_OPTIONS.model_dump(mode="json"),
                **self.runtime}

    def _case(self, case_id: str) -> ExpertCase:
        case = next((c for c in self.cases if c.case_id == case_id), None)
        if case is None:
            raise ExpertConflictError("Unbekannter Ground-Truth-Fall.")
        return case

    # ------------------------------------------------------------------ Durchläufe
    def start_run(self, case_id: str) -> dict[str, Any]:
        """Legt einen neuen Durchlauf an (mit eigener Run-ID); frühere Durchläufe desselben Falls bleiben unberührt."""
        case = self._case(case_id)
        now = now_iso_ms()
        rec = self.store.create_recording(case_id=case.case_id, question=case.question,
                                          workflow_version=WORKFLOW_VERSION, configuration=self._config(),
                                          first_step=question_step(case.case_id, case.question, now), now=now)
        return self.summary(rec["recording_id"])

    def _recording(self, recording_id: str | None) -> dict[str, Any]:
        rec = self.store.recording(recording_id) if recording_id else None
        if rec is None:
            raise ExpertConflictError("Der Durchlauf existiert nicht.")
        return rec

    def require_open(self, recording_id: str | None) -> dict[str, Any]:
        """Durchlauf, der noch aufgezeichnet werden darf (Entwurf, nicht abgeschlossen)."""
        rec = self._recording(recording_id)
        if rec["approval"] != "draft" or rec["status"] == "completed":
            raise ExpertConflictError("Der Durchlauf ist abgeschlossen oder nicht mehr veränderbar.")
        return rec

    def summary(self, recording_id: str) -> dict[str, Any]:
        rec = self._recording(recording_id)
        return summary_of(rec, self.store.recording_steps(recording_id))

    def document(self, recording_id: str) -> dict[str, Any]:
        rec = self._recording(recording_id)
        return assemble_document(rec, self.store.recording_steps(recording_id))

    def runs(self, case_id: str | None = None, approval: str | None = None,
             status: str | None = None) -> list[dict[str, Any]]:
        out = []
        for rec in self.store.recordings(case_id):
            if (approval and rec["approval"] != approval) or (status and rec["status"] != status):
                continue
            out.append(summary_of(rec, self.store.recording_steps(rec["recording_id"])))
        return out

    def cases_overview(self) -> list[dict[str, Any]]:
        runs = self.runs()
        return [{"case_id": c.case_id, "order": c.order, "question": c.question,
                 "runs": [r for r in runs if r["case_id"] == c.case_id]} for c in self.cases]

    def state(self, recording_id: str) -> dict[str, Any]:
        """Zustand für die Workflow-Ansicht (wie im Expertenmodus, aber ohne Fragebogen)."""
        rec = self._recording(recording_id)
        steps = self.store.recording_steps(recording_id)
        doc = assemble_document(rec, steps)
        profile = result = None
        phase = "start"
        derived = step_of(doc, STEP_REQUIREMENTS)
        if derived["status"] == "ok":
            profile, phase = derived["output"]["profile"], "profile"
        final = step_of(doc, STEP_RESULT)
        if final["status"] == "ok":
            result, phase = final["output"]["response"], "recommendation"
        return {"recording": summary_of(rec, steps), "question": rec["research_question"],
                "phase": phase, "profile": profile, "result": result}

    # ------------------------------------------------------------------ Schritte aufzeichnen
    def stored_profile(self, recording_id: str) -> dict[str, Any] | None:
        step = step_of(self.document(recording_id), STEP_REQUIREMENTS)
        return step["output"]["profile"] if step["status"] == "ok" else None

    def recording_analyzer(self, base: ResearchAnalyzer) -> tuple[ResearchAnalyzer, EventLog, dict[str, Any]]:
        """Analyzer für einen Durchlauf: dasselbe Backend, aber mit protokollierendem Proxy (ohne Backend: Regelfallback)."""
        log_ = EventLog()
        backend = base.backend
        return (ResearchAnalyzer(RecordingBackend(backend, log_) if backend is not None else None),
                log_, llm_info(backend))

    def record_derivation(self, recording_id: str, profile: RequirementProfile, started_at: str, log_: EventLog,
                          info: dict[str, Any]) -> None:
        rec = self._recording(recording_id)
        self.store.add_recording_steps(
            recording_id, [requirements_step(rec["research_question"], profile, started_at, now_iso_ms(),
                                             log_.events, info)], status=None, now=now_iso_ms())

    def record_result(self, recording_id: str, profile: RequirementProfile, response: RecommendationResponse,
                      trace: dict[str, Any], started_at: str) -> None:
        """Konkretisierung, Suche, Kombination und Ergebnis; danach gilt der Durchlauf als abgeschlossen."""
        now = now_iso_ms()
        steps = []
        if step_of(self.document(recording_id), STEP_CONFIRMATION)["status"] != "ok":
            steps.append(confirmation_step(profile, started_at))
        steps += result_steps(profile, response, trace, started_at, now)
        self.store.add_recording_steps(recording_id, steps, status="completed", now=now)

    def record_error(self, recording_id: str, step_id: str, started_at: str,
                     events: list[dict[str, Any]] | None = None) -> None:
        """Hält einen fehlgeschlagenen Versuch fest; darf den Fehlerpfad nie selbst abbrechen."""
        try:
            self.store.add_recording_steps(recording_id, [error_step(step_id, started_at, events)],
                                           status=None, now=now_iso_ms())
        except Exception:  # noqa: BLE001 – Fehlerpfad, Ursache nur im Log
            log.error("Fehlgeschlagener Schritt konnte nicht gespeichert werden", exc_info=True)

    # ------------------------------------------------------------------ Freigabe
    def approve(self, recording_id: str) -> dict[str, Any]:
        self.store.approve_recording(recording_id, STEP_IDS, now_iso_ms())
        return self.summary(recording_id)

    def discard(self, recording_id: str) -> dict[str, Any]:
        self.store.discard_recording(recording_id, now_iso_ms())
        return self.summary(recording_id)

    # ------------------------------------------------------------------ FINAL-Zusammenstellung
    def final_overview(self) -> dict[str, Any]:
        """Je Fall die freigegebenen Durchläufe (Auswahlgrundlage) und die veröffentlichten Versionen."""
        approved = self.runs(approval="approved")
        return {"cases": [{"case_id": c.case_id, "order": c.order, "question": c.question,
                           "approved_runs": [r for r in approved if r["case_id"] == c.case_id]} for c in self.cases],
                "versions": self.versions()}

    def versions(self) -> list[dict[str, Any]]:
        return [{"version": v["version"], "label": v["label"], "created_at": v["created_at"],
                 "content_hash": v["content_hash"], "case_count": v["case_count"], "cases": v["cases"]}
                for v in self.store.final_versions()]

    def _validated_selection(self, selection: list[dict[str, str]]) -> tuple[list[dict[str, Any]], list[str]]:
        """Prüft die Auswahl (Reihenfolge = Listenreihenfolge); liefert Fälle für die Version und Fehlermeldungen."""
        errors: list[str] = []
        chosen: list[dict[str, Any]] = []
        seen: set[str] = set()
        known = {c.case_id for c in self.cases}
        if not selection:
            errors.append("Es wurde kein Fall ausgewählt.")
        for i, item in enumerate(selection, start=1):
            case_id, rec_id = item.get("case_id"), item.get("recording_id")
            rec = self.store.recording(rec_id) if rec_id else None
            if case_id in seen:
                errors.append(f"Position {i}: Der Fall ist mehrfach ausgewählt.")
            elif rec is None or rec["case_id"] != case_id or case_id not in known:
                errors.append(f"Position {i}: Fall und Durchlauf passen nicht zusammen.")
            elif rec["approval"] != "approved" or rec["status"] != "completed":
                errors.append(f"Position {i}: Der Durchlauf ist nicht freigegeben und abgeschlossen.")
            else:
                doc = assemble_document(rec, self.store.recording_steps(rec["recording_id"]))
                if any(s["status"] != "ok" for s in doc["steps"]):
                    errors.append(f"Position {i}: Der Durchlauf ist unvollständig.")
                else:
                    chosen.append({"case_id": case_id, "run_id": doc["run_id"], "content_hash": doc["content_hash"],
                                   "recording": doc})
            seen.add(str(case_id))
        return chosen, errors

    def preview_selection(self, selection: list[dict[str, str]]) -> dict[str, Any]:
        chosen, errors = self._validated_selection(selection)
        return {"valid": not errors, "errors": errors, "case_count": len(chosen),
                "cases": [{"position": i, "case_id": c["case_id"], "run_id": c["run_id"],
                           "question": c["recording"]["research_question"]} for i, c in enumerate(chosen, start=1)],
                "content_hash": version_hash(chosen) if chosen and not errors else None}

    def publish(self, selection: list[dict[str, str]], label: str) -> dict[str, Any]:
        """Veröffentlicht eine neue, unveränderliche FINAL-Version aus freigegebenen, abgeschlossenen Durchläufen."""
        chosen, errors = self._validated_selection(selection)
        if errors:
            raise ExpertConflictError(errors[0])
        now = now_iso()
        label = label.strip() or "FINAL"
        number = self.store.insert_final_version(version=None, label=label, cases=chosen, now=now,
                                                 content_hash=version_hash(chosen))
        write_version_file(self.settings.expert_final_dir, version_document(number, label, now, chosen))
        return next(v for v in self.versions() if v["version"] == number)

    def version_document(self, version: int) -> dict[str, Any]:
        v = self.store.final_version(version)
        if v is None:
            raise ExpertConflictError("Die FINAL-Version existiert nicht.")
        cases = [{"case_id": c["case_id"], "run_id": c["run_id"], "content_hash": c["content_hash"],
                  "recording": self.store.final_recording(version, c["position"])} for c in v["cases"]]
        return version_document(version, v["label"], v["created_at"], cases)

    # ------------------------------------------------------------------ Export
    def export_all(self) -> dict[str, Any]:
        return {"exported_at": now_iso(), "workflow_version": WORKFLOW_VERSION,
                "runs": [self.document(r["recording_id"]) for r in self.runs()], "versions": self.versions()}


def build_dev_service(settings: Settings, store: ExpertStore, *, llm_configured: bool,
                      semantic_search_configured: bool) -> DevRecordingService:
    cases = load_cases(settings.expert_test_cases_path)
    return DevRecordingService(settings, cases, store, {"llm_configured": llm_configured,
                                                        "semantic_search_configured": semantic_search_configured})
