"""Aufzeichnung eines Workflow-Durchlaufs (DEV): Protokoll des LLM-Streams und Aufbau der Schritt-Dokumente.

Der echte Workflow bleibt unverändert. Ein Proxy um das Analyse-Backend protokolliert Anfrage, Stream-Deltas und
Ergebnis; die Schritt-Bauer machen aus den Ergebnissen der Dienste die sechs Dokumente der Aufzeichnung
(Forschungsfrage, Ableitung, Konkretisierung, Datensatzsuche, Kombination, Ergebnis). Gespeichert werden nur
tatsächlich entstandene Ergebnisse, nie Fehlerdetails oder Zugangsdaten.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from typing import Any

from ..models.requirements import RequirementProfile
from ..models.results import RecommendationResponse
from .workflow import (
    ANALYSIS_METHOD, FIXED_FILTERS, FIXED_OPTIONS, RECORDING_SCHEMA_VERSION, SEARCH_METHOD, STEP_COMBINATION,
    STEP_CONFIRMATION, STEP_IDS, STEP_QUESTION, STEP_REQUIREMENTS, STEP_RESULT, STEP_SEARCH, canonical_json,
    content_hash, now_iso_ms,
)


def jsonable(value: Any) -> Any:
    """Wandelt Ergebnisse (auch Spuren der Dienste) in reine JSON-Werte um."""
    return json.loads(canonical_json(value))


class EventLog:
    """Ereignisprotokoll eines Schritts; `t_ms` ist der Abstand zum Beginn des Schritts."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self._t0 = time.monotonic()

    def log(self, kind: str, data: Any = None) -> None:
        self.events.append({"t_ms": int((time.monotonic() - self._t0) * 1000), "at": now_iso_ms(),
                            "type": kind, "data": data})


class RecordingBackend:
    """Proxy um das Analyse-Backend: reicht Aufrufe unverändert durch und protokolliert sie.

    `stream` gibt es nur, wenn das echte Backend es hat (sonst bleibt das Verhalten des `ResearchAnalyzer` gleich).
    """

    def __init__(self, backend: Any, log: EventLog) -> None:
        self._backend = backend
        self._log = log
        self.model = getattr(backend, "model", None)
        if hasattr(backend, "stream"):
            self.stream = self._stream  # type: ignore[method-assign]

    def analyze(self, question: str) -> Any:
        self._log.log("llm_request_started", {"mode": "analyze"})
        try:
            result = self._backend.analyze(question)
        except Exception as exc:
            self._log.log("llm_error", {"error_class": type(exc).__name__})
            raise
        self._log.log("llm_result", result.model_dump(mode="json"))
        return result

    def _stream(self, question: str) -> Iterator[Any]:
        self._log.log("llm_request_started", {"mode": "stream"})
        previous = ""
        try:
            for part in self._backend.stream(question):
                if isinstance(part, str):
                    self._log.log("llm_delta", {"delta": part[len(previous):] if part.startswith(previous) else part})
                    previous = part
                else:
                    self._log.log("llm_final", part.model_dump(mode="json"))
                yield part
        except Exception as exc:
            self._log.log("llm_error", {"error_class": type(exc).__name__})
            raise


def llm_info(backend: Any) -> dict[str, Any]:
    """Angaben zum Modell für die Aufzeichnung (nie der Schlüssel)."""
    return {"llm_used": backend is not None, "model": getattr(backend, "model", None)}


# ---------------------------------------------------------------------- Schritt-Bauer
def _step(step_id: str, started_at: str, completed_at: str, *, input: Any, output: Any,
          events: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {"step_id": step_id, "status": "ok", "started_at": started_at, "completed_at": completed_at,
            "events": events or [], "input": jsonable(input), "output": jsonable(output)}


def question_step(case_id: str, question: str, now: str) -> dict[str, Any]:
    return _step(STEP_QUESTION, now, now, input={"case_id": case_id}, output={"question": question})


def requirements_step(question: str, profile: RequirementProfile, started_at: str, completed_at: str,
                      events: list[dict[str, Any]], info: dict[str, Any]) -> dict[str, Any]:
    return _step(STEP_REQUIREMENTS, started_at, completed_at, input={"question": question, "method": ANALYSIS_METHOD, **info},
                 output={"profile": profile.model_dump(mode="json")}, events=events)


def confirmation_step(profile: RequirementProfile, now: str) -> dict[str, Any]:
    """Im Expertentest sind Anforderungen, Filter und Optionen fest: die Konkretisierung bestätigt sie unverändert."""
    return _step(STEP_CONFIRMATION, now, now, input={"profile": profile.model_dump(mode="json")},
                 output={"profile": profile.model_dump(mode="json"), "filters": FIXED_FILTERS.model_dump(mode="json"),
                         "options": FIXED_OPTIONS.model_dump(mode="json")})


def result_steps(profile: RequirementProfile, response: RecommendationResponse, trace: dict[str, Any],
                 started_at: str, completed_at: str) -> list[dict[str, Any]]:
    """Schritte 4–6 aus dem Ergebnis eines einzigen `recommend`-Aufrufs."""
    full = response.model_dump(mode="json")
    search_in = {"profile": profile.model_dump(mode="json"), "filters": FIXED_FILTERS.model_dump(mode="json"),
                 "options": FIXED_OPTIONS.model_dump(mode="json"), "search_method": SEARCH_METHOD}
    return [
        _step(STEP_SEARCH, started_at, completed_at, input=search_in,
              output={"search_mode": full["search_mode"], "query_terms": full["query_terms"],
                      "datasets": full["datasets"], "excluded": full["excluded"], "notices": full["notices"],
                      "trace": trace.get("search", {})}),
        _step(STEP_COMBINATION, started_at, completed_at,
              input={"datasets": [d["abbreviation"] for d in full["datasets"]]},
              output={"primary_recommendation": full["primary_recommendation"], "alternatives": full["alternatives"],
                      "candidates": trace.get("candidates", []), "rejected": trace.get("rejected", [])}),
        _step(STEP_RESULT, started_at, completed_at, input={"source": STEP_COMBINATION}, output={"response": full}),
    ]


def error_step(step_id: str, started_at: str, events: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Fehlgeschlagener Versuch (ohne Details); bleibt als Versuch sichtbar, blockiert aber keine Wiederholung."""
    return {"step_id": step_id, "status": "error", "started_at": started_at, "completed_at": now_iso_ms(),
            "events": jsonable(events or []), "input": None, "output": {"error": "Der Schritt ist fehlgeschlagen."}}


# ---------------------------------------------------------------------- Dokument
def run_label(number: int) -> str:
    return f"run_{number:03d}"


def assemble_document(recording: dict[str, Any], steps: list[dict[str, Any]]) -> dict[str, Any]:
    """Vollständiges JSON-Dokument eines Durchlaufs aus Kopfzeile und Schritt-Dokumenten.

    Je Schritt zählt der jüngste erfolgreiche Versuch; fehlgeschlagene Versuche stehen getrennt unter `failed_attempts`.
    """
    ok: dict[str, dict[str, Any]] = {}
    for s in steps:
        if s["status"] == "ok":
            ok[s["step_id"]] = s
    ordered = [{k: v for k, v in ok[i].items() if k != "seq"} if i in ok else
               {"step_id": i, "status": "pending", "started_at": None, "completed_at": None,
                "events": [], "input": None, "output": None} for i in STEP_IDS]
    result = ok.get(STEP_RESULT)
    doc = {
        "schema_version": RECORDING_SCHEMA_VERSION,
        "gt_case_id": recording["case_id"],
        "run_id": run_label(recording["run_number"]),
        "recording_id": recording["recording_id"],
        "workflow_version": recording["workflow_version"],
        "created_at": recording["created_at"],
        "completed_at": recording["completed_at"],
        "status": recording["status"],
        "approval": recording["approval"],
        "approved_at": recording["approved_at"],
        "research_question": recording["research_question"],
        "configuration": recording["configuration"],
        "steps": ordered,
        "failed_attempts": [{k: v for k, v in s.items() if k != "seq"} for s in steps if s["status"] == "error"],
        "final_recommendation": (result["output"]["response"].get("primary_recommendation") if result else None),
    }
    doc["content_hash"] = document_content_hash(doc)
    return doc


def document_content_hash(doc: dict[str, Any]) -> str:
    """Prüfsumme über den fachlichen Inhalt (ohne Freigabestatus und Hash selbst)."""
    core = {k: doc[k] for k in ("schema_version", "gt_case_id", "run_id", "workflow_version",
                                "research_question", "configuration", "steps")}
    return content_hash(core)


def step_of(doc: dict[str, Any], step_id: str) -> dict[str, Any]:
    return next(s for s in doc["steps"] if s["step_id"] == step_id)


def summary_of(recording: dict[str, Any], steps: list[dict[str, Any]]) -> dict[str, Any]:
    """Kurzfassung für Listen (ohne Schrittinhalte)."""
    done = sorted({s["step_id"] for s in steps if s["status"] == "ok"}, key=STEP_IDS.index)
    return {"recording_id": recording["recording_id"], "case_id": recording["case_id"],
            "run_id": run_label(recording["run_number"]), "status": recording["status"],
            "approval": recording["approval"], "created_at": recording["created_at"],
            "updated_at": recording["updated_at"], "completed_at": recording["completed_at"],
            "steps_done": done, "steps_failed": sum(1 for s in steps if s["status"] == "error")}
