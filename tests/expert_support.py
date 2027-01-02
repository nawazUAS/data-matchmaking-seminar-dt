"""Gemeinsame Hilfen der Expertentest-Tests: DEV-Aufzeichnung, Freigabe und Veröffentlichung einer FINAL-Version.

Kein echtes OpenAI, kein echtes Blob: `FakeBackend`/`StreamingFake`, `build_services(use_openai=False)`.
"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from backend.config import Settings
from backend.container import build_services
from backend.main import create_app
from tests.test_backend_requirements_and_analyzer import FakeBackend, StreamingFake, _llm

TOKEN = "admin-token-mit-mindestens-16-zeichen"
ADMIN = {"X-Admin-Token": TOKEN}
SNAPSHOTS = ['{"research_subjects":[{"text":"Hochwasserrisiken","origin":"explicit","confidence":"high",'
             '"rationale":""}],"research_objective":null,"required_information":[{"text":"Kreditvergabe","origin"']


class CountingBackend(FakeBackend):
    """Streamt zwei Vorschauen und zählt die Aufrufe (für die Prüfung, dass FINAL nichts neu berechnet)."""

    def __init__(self):
        super().__init__(_llm())
        self.questions: list[str] = []
        self.stream_calls = 0

    def analyze(self, question):
        self.questions.append(question)
        return super().analyze(question)

    def stream(self, question):
        self.stream_calls += 1
        self.questions.append(question)
        yield from StreamingFake([*SNAPSHOTS, _llm()]).stream(question)


def settings(tmp_path: Path, mode: str, **override) -> Settings:
    args = dict(openai_api_key=None, expert_test_db_path=tmp_path / "expert.sqlite3", expert_admin_token=TOKEN,
                cache_dir=tmp_path / "cache", expert_final_dir=tmp_path / "final",
                expert_replay_max_gap_ms=0, expert_replay_step_delay_s=0.0)
    if mode == "dev":
        args["expert_test_mode_dev"] = True
    elif mode == "final":
        args["expert_test_mode_final"] = True
    args.update(override)
    return Settings(**args)


def client(tmp_path: Path, mode: str, backend=None, **override) -> TestClient:
    services = build_services(settings(tmp_path, mode, **override), analyzer_backend=backend or CountingBackend(),
                              use_openai=False)
    return TestClient(create_app(services=services), raise_server_exceptions=False)


def case_ids(c: TestClient) -> list[str]:
    return [x["case_id"] for x in c.get("/api/expert/dev/cases", headers=ADMIN).json()["cases"]]


def run_headers(recording_id: str) -> dict:
    return {**ADMIN, "X-Expert-Run": recording_id}


def analyze(c: TestClient, recording_id: str) -> list[dict]:
    res = c.post("/api/analyze/stream", json={"question": "wird ignoriert"}, headers=run_headers(recording_id))
    assert res.status_code == 200, res.text
    return [json.loads(line) for line in res.text.splitlines() if line.strip()]


def record_run(c: TestClient, case_id: str, *, approve: bool = True) -> str:
    """Zeichnet einen vollständigen Durchlauf auf (Schritte 1–6) und gibt ihn optional frei."""
    res = c.post("/api/expert/dev/runs", json={"case_id": case_id}, headers=ADMIN)
    assert res.status_code == 200, res.text
    recording_id = res.json()["recording_id"]
    events = analyze(c, recording_id)
    assert events[-1]["type"] == "final"
    res = c.post("/api/recommend", json={"profile": events[-1]["data"]}, headers=run_headers(recording_id))
    assert res.status_code == 200, res.text
    if approve:
        assert c.post(f"/api/expert/dev/runs/{recording_id}/approve", headers=ADMIN).status_code == 200
    return recording_id


def publish(c: TestClient, selection: list[tuple[str, str]], label: str = "Test") -> dict:
    res = c.post("/api/expert/dev/final/publish", headers=ADMIN, json={
        "label": label, "selection": [{"case_id": a, "recording_id": b} for a, b in selection]})
    assert res.status_code == 200, res.text
    return res.json()


def build_final_dir(tmp_path: Path, count: int = 10) -> Path:
    """Zeichnet `count` Fälle auf, gibt sie frei und veröffentlicht sie; liefert das Verzeichnis der Versionsdateien."""
    c = client(tmp_path, "dev")
    ids = case_ids(c)[:count]
    publish(c, [(case_id, record_run(c, case_id)) for case_id in ids])
    return tmp_path / "final"
