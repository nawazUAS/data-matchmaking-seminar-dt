"""HTTP-Routen des FINAL-Modus (nur eingebunden, wenn `EXPERT_TEST_MODE_FINAL` aktiv ist).

Außerdem die Varianten von `/api/analyze/stream` und `/api/recommend` für den FINAL-Modus: Die Forschungsfrage kommt
vom Server (aktueller Fall) und die Ergebnisse sind die Wiedergabe einer freigegebenen Aufzeichnung; es läuft kein
LLM, keine Suche und keine Kombination. Jeder abgespielte Schritt wird gespeichert.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Literal

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel

from ..container import Services
from ..expert_test.cases import ExpertAccessError, ExpertConflictError, ExpertTestError
from ..expert_test.questionnaire import RatingSubmission
from ..expert_test.replay import preview_timeline
from ..expert_test.service import COOKIE_NAME, now_iso
from ..models.results import RecommendationResponse

log = logging.getLogger("matchmaking.expert")
router = APIRouter(prefix="/api/expert")

COOKIE_MAX_AGE_S = 30 * 24 * 3600


class StartRequest(BaseModel):
    restart: bool = False


def _services(request: Request) -> Services:
    s: Services = request.app.state.services
    if s.expert is None:
        raise HTTPException(status_code=404, detail="Nicht verfügbar.")
    return s


@contextmanager
def _errors():
    """Übersetzt fachliche Fehler in HTTP-Status; Meldungen des Expertentests sind deutsch und ohne Interna."""
    try:
        yield
    except ExpertAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ExpertConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ExpertTestError as exc:
        log.error("Expertentest-Fehler: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail="Der Expertentest ist derzeit nicht verfügbar.") from exc


def reject_direct_access() -> None:
    """Im Expertentest läuft der Workflow nur über die gesteuerten Routen (feste Frage, feste Verfahren)."""
    raise HTTPException(status_code=403, detail="Im Expertentest nicht verfügbar.")


# ---------------------------------------------------------------------- Session und Bewertung
@router.get("/state")
def get_state(request: Request) -> dict:
    expert = _services(request).expert
    with _errors():
        return expert.state(expert.find_session(request.cookies.get(COOKIE_NAME)))


def _set_cookie(request: Request, response: Response, token: str) -> None:
    response.set_cookie(COOKIE_NAME, token, max_age=COOKIE_MAX_AGE_S, httponly=True, samesite="strict",
                        secure=request.url.scheme == "https", path="/")


@router.post("/session")
def start_session(request: Request, response: Response, body: StartRequest | None = None) -> dict:
    expert = _services(request).expert
    with _errors():
        token, state = expert.start_session(request.cookies.get(COOKIE_NAME), bool(body and body.restart))
    if token:
        _set_cookie(request, response, token)
    return state


@router.post("/reset")
def reset(request: Request, response: Response) -> dict:
    """Verwirft den laufenden Durchlauf und beginnt mit einer neuen Session bei Fall 1."""
    expert = _services(request).expert
    with _errors():
        token, state = expert.reset(request.cookies.get(COOKIE_NAME))
    _set_cookie(request, response, token)
    return state


@router.post("/rating")
def submit_rating(body: RatingSubmission, request: Request) -> dict:
    expert = _services(request).expert
    with _errors():
        return expert.submit_rating(request.cookies.get(COOKIE_NAME), body)


class DraftBody(BaseModel):
    case_index: int
    answers: dict[str, str | None] = {}


@router.put("/draft")
def save_draft(body: DraftBody, request: Request) -> dict:
    """Speichert unvollständige Fragebogenantworten (Entwurf); der Workflow selbst bleibt schreibgeschützt."""
    expert = _services(request).expert
    try:
        with _errors():
            return expert.save_draft(request.cookies.get(COOKIE_NAME), body.case_index, body.answers)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Ungültige Eingabe.") from exc


def _admin(request: Request, token: str | None):
    expert = _services(request).expert
    if not expert.admin_allowed(token):
        raise HTTPException(status_code=403, detail="Kein Zugriff.")
    return expert


@router.get("/admin/sessions")
def admin_sessions(request: Request, x_admin_token: str | None = Header(default=None)) -> dict:
    """Sessions mit Fortschritt und Bewertungen (pseudonymisierte Teilnehmer-IDs); nur mit Admin-Token im Header."""
    expert = _admin(request, x_admin_token)
    with _errors():
        versions = [{k: v[k] for k in ("version", "label", "created_at", "case_count", "content_hash")}
                    for v in expert.store.final_versions()]
        return {"sessions": expert.admin_sessions(), "versions": versions}


@router.get("/admin/export")
def export(request: Request, fmt: Literal["json", "csv"] = Query("json", alias="format"),
           x_admin_token: str | None = Header(default=None)) -> Response:
    """Auswertungs-Export. Der Token steht im Header (nie in der URL); ohne gültigen Token ist der Export gesperrt."""
    expert = _admin(request, x_admin_token)
    with _errors():
        if fmt == "csv":
            return Response(expert.export_csv(), media_type="text/csv; charset=utf-8",
                            headers={"Content-Disposition": 'attachment; filename="expert_test_export.csv"'})
        return JSONResponse(expert.export_json(),
                            headers={"Content-Disposition": 'attachment; filename="expert_test_export.json"'})


# ---------------------------------------------------------------------- Workflow-Schritte (Wiedergabe)
def analyze_stream(s: Services, request: Request) -> StreamingResponse:
    """Wie `/api/analyze/stream`, aber als Wiedergabe der freigegebenen Aufzeichnung des aktuellen Falls.

    Es wird weder ein LLM aufgerufen noch etwas berechnet; das Profil wird je Lauf nur einmal abgespielt und gespeichert.
    """
    expert = s.expert
    with _errors():
        ctx = expert.require_run(request.cookies.get(COOKIE_NAME))
        stored = expert.stored_profile(ctx)
        doc = None if stored is not None else expert.recorded(ctx)

    def line(kind: str, data: object) -> str:
        return json.dumps({"type": kind, "data": data}, ensure_ascii=False) + "\n"

    def lines() -> Iterator[str]:
        if stored is not None:  # Wiederholung oder Neuladen: gespeichertes Profil
            yield line("final", stored)
            return
        started = now_iso()
        try:
            for gap, preview in preview_timeline(doc, s.settings.expert_replay_max_gap_ms):
                if gap:
                    time.sleep(gap)
                yield line("preview", preview)
            profile = expert.record_replayed_derivation(ctx, doc, started)
            yield line("final", profile.model_dump(mode="json"))
        except Exception as exc:  # keine Details an den Nutzer; Ursache nur im Log
            log.error("Wiedergabe der Ableitung fehlgeschlagen (%s)", type(exc).__name__, exc_info=True)
            expert.record_error(ctx, "requirements_derived", started)
            yield json.dumps({"type": "error", "detail": "Die Analyse ist fehlgeschlagen. Bitte erneut versuchen."}) + "\n"

    return StreamingResponse(lines(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


def recommend(s: Services, request: Request) -> RecommendationResponse:
    """Wie `/api/recommend`, aber als Wiedergabe: alle Experten erhalten exakt dasselbe aufgezeichnete Ergebnis.

    Angaben des Clients (Profil, Filter, Optionen) werden bewusst ignoriert; Suche und Kombination laufen nicht.
    """
    expert = s.expert
    with _errors():
        ctx = expert.require_run(request.cookies.get(COOKIE_NAME))
        if expert.stored_profile(ctx) is None:
            raise ExpertConflictError("Die Anforderungen wurden noch nicht abgeleitet.")
        stored = expert.stored_result(ctx)
        doc = None if stored is not None else expert.recorded(ctx)
    if stored is not None:
        return RecommendationResponse.model_validate(stored)
    started = now_iso()
    if s.settings.expert_replay_step_delay_s > 0:
        time.sleep(s.settings.expert_replay_step_delay_s)
    try:
        with _errors():
            return expert.record_replayed_result(ctx, doc, started)
    except Exception:
        expert.record_error(ctx, "recommendation", started)
        raise
