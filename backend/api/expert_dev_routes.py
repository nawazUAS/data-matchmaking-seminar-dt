"""HTTP-Routen des DEV-Modus (nur eingebunden, wenn `EXPERT_TEST_MODE_DEV` aktiv ist).

Alle Routen sind nur mit Administrator-Token im Header `X-Admin-Token` erreichbar (nie in der URL). Außerdem die
DEV-Varianten von `/api/analyze/stream` und `/api/recommend`: Sie führen den echten Workflow aus (LLM, Suche,
Kombination) und zeichnen jeden Schritt unmittelbar nach Abschluss auf; der Durchlauf steht im Header `X-Expert-Run`.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from ..container import Services
from ..expert_test.cases import ExpertConflictError
from ..expert_test.dev_service import DevRecordingService
from ..expert_test.workflow import FIXED_FILTERS, FIXED_OPTIONS, STEP_REQUIREMENTS, STEP_SEARCH, now_iso_ms
from ..models.requirements import RequirementProfile
from ..models.results import RecommendationResponse
from .expert_routes import _errors

log = logging.getLogger("matchmaking.expert")


def _dev(request: Request, x_admin_token: str | None = Header(default=None)) -> DevRecordingService:
    s: Services = request.app.state.services
    if s.dev is None:
        raise HTTPException(status_code=404, detail="Nicht verfügbar.")
    if not s.dev.admin_allowed(x_admin_token):
        raise HTTPException(status_code=403, detail="Kein Zugriff.")
    return s.dev


Dev = Annotated[DevRecordingService, Depends(_dev)]
router = APIRouter(prefix="/api/expert/dev")


def _download(document: dict, name: str) -> JSONResponse:
    return JSONResponse(document, headers={"Content-Disposition": f'attachment; filename="{name}"'})


class RunRequest(BaseModel):
    case_id: str = Field(min_length=1, max_length=200)


class SelectionItem(BaseModel):
    case_id: str = Field(max_length=200)
    recording_id: str = Field(max_length=64)


class SelectionRequest(BaseModel):
    selection: list[SelectionItem] = Field(max_length=100)


class PublishRequest(SelectionRequest):
    label: str = Field(default="", max_length=120)


def _selection(body: SelectionRequest) -> list[dict[str, str]]:
    return [i.model_dump() for i in body.selection]


# ---------------------------------------------------------------------- Durchläufe
@router.get("/cases")
def cases(dev: Dev) -> dict:
    with _errors():
        return {"cases": dev.cases_overview()}


@router.post("/runs")
def start_run(body: RunRequest, dev: Dev) -> dict:
    with _errors():
        return dev.start_run(body.case_id)


@router.get("/runs")
def runs(dev: Dev, case_id: str | None = None, approval: Literal["draft", "approved", "discarded"] | None = None,
         status: Literal["in_progress", "completed", "failed"] | None = None) -> dict:
    with _errors():
        return {"runs": dev.runs(case_id, approval, status)}


@router.get("/runs/{recording_id}")
def run_detail(recording_id: str, dev: Dev) -> dict:
    with _errors():
        return dev.document(recording_id)


@router.get("/runs/{recording_id}/download")
def run_download(recording_id: str, dev: Dev) -> JSONResponse:
    with _errors():
        doc = dev.document(recording_id)
    return _download(doc, f"{doc['gt_case_id']}_{doc['run_id']}.json")


@router.get("/runs/{recording_id}/state")
def run_state(recording_id: str, dev: Dev) -> dict:
    with _errors():
        return dev.state(recording_id)


@router.post("/runs/{recording_id}/approve")
def approve(recording_id: str, dev: Dev) -> dict:
    with _errors():
        return dev.approve(recording_id)


@router.post("/runs/{recording_id}/discard")
def discard(recording_id: str, dev: Dev) -> dict:
    with _errors():
        return dev.discard(recording_id)


@router.get("/export")
def export(dev: Dev) -> JSONResponse:
    with _errors():
        return _download(dev.export_all(), "expert_dev_export.json")


# ---------------------------------------------------------------------- FINAL-Zusammenstellung
@router.get("/final/overview")
def final_overview(dev: Dev) -> dict:
    with _errors():
        return dev.final_overview()


@router.post("/final/preview")
def final_preview(body: SelectionRequest, dev: Dev) -> dict:
    with _errors():
        return dev.preview_selection(_selection(body))


@router.post("/final/publish")
def final_publish(body: PublishRequest, dev: Dev) -> dict:
    with _errors():
        return dev.publish(_selection(body), body.label)


@router.get("/final/versions/{version}/download")
def version_download(version: int, dev: Dev) -> JSONResponse:
    with _errors():
        return _download(dev.version_document(version), f"final_v{version:03d}.json")


# ---------------------------------------------------------------------- Workflow (echte Ausführung mit Aufzeichnung)
def _run_id(request: Request) -> str | None:
    return request.headers.get("x-expert-run")


def _admin_only(s: Services, request: Request) -> DevRecordingService:
    """Workflow-Aufrufe im DEV-Modus brauchen Administrator-Token und Durchlauf-ID."""
    return _dev(request, request.headers.get("x-admin-token"))


def analyze_stream(s: Services, request: Request) -> StreamingResponse:
    """Wie `/api/analyze/stream`, aber mit der Frage des Durchlaufs; Ableitung und Stream werden aufgezeichnet."""
    dev = _admin_only(s, request)
    recording_id = _run_id(request)
    with _errors():
        rec = dev.require_open(recording_id)
        stored = dev.stored_profile(rec["recording_id"])
    analyzer, log_, info = dev.recording_analyzer(s.analyzer)

    def line(kind: str, data: object) -> str:
        return json.dumps({"type": kind, "data": data}, ensure_ascii=False) + "\n"

    def lines() -> Iterator[str]:
        if stored is not None:  # Fortsetzen: bereits aufgezeichnete Ableitung, kein zweiter LLM-Aufruf
            yield line("final", stored)
            return
        started = now_iso_ms()
        try:
            for kind, payload in analyzer.analyze_stream(rec["research_question"], "llm"):
                if kind == "final":
                    dev.record_derivation(rec["recording_id"], payload, started, log_, info)
                    yield line("final", payload.model_dump(mode="json"))
                else:
                    log_.log("preview", payload)
                    yield line(kind, payload)
        except Exception as exc:  # keine Details an den Client; Ursache nur im Log
            log.error("Streaming-Analyse (DEV) fehlgeschlagen (%s)", type(exc).__name__, exc_info=True)
            dev.record_error(rec["recording_id"], STEP_REQUIREMENTS, started, log_.events)
            yield json.dumps({"type": "error", "detail": "Die Analyse ist fehlgeschlagen. Bitte erneut versuchen."}) + "\n"

    return StreamingResponse(lines(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


def recommend(s: Services, request: Request) -> RecommendationResponse:
    """Wie `/api/recommend`, aber mit dem aufgezeichneten Profil, festen Filtern und hybrider Suche (echte Ausführung)."""
    dev = _admin_only(s, request)
    with _errors():
        rec = dev.require_open(_run_id(request))
        derived = dev.stored_profile(rec["recording_id"])
        if derived is None:
            raise ExpertConflictError("Die Anforderungen wurden noch nicht abgeleitet.")
    profile = RequirementProfile.model_validate(derived)
    started = now_iso_ms()
    trace: dict = {}
    try:
        response = s.recommender.recommend(profile, FIXED_FILTERS, FIXED_OPTIONS, trace=trace)
        with _errors():
            dev.record_result(rec["recording_id"], profile, response, trace, started)
    except Exception:
        dev.record_error(rec["recording_id"], STEP_SEARCH, started)
        raise
    return response
