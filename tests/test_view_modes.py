"""Nutzersicht und Entwicklersicht (`DEVELOPER_MODE`): Umschaltung, automatische Auswahl und Fallbacks im Backend."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from backend.config import Settings, load_settings
from backend.container import build_services
from backend.main import create_app
from tests.conftest import ROOT
from tests.test_backend_requirements_and_analyzer import FakeBackend, _llm
from tests.test_backend_search import BrokenEmbedder, FakeEmbedder

Q = "Welchen Einfluss haben regionale Hochwasserrisiken auf die Kreditvergabe deutscher Banken?"
CACHE = ROOT / ".cache" / "test-view-modes"


def _client(developer: bool, backend=None, embedder=None, tmp_path=None) -> TestClient:
    settings = Settings(openai_api_key=None, developer_mode=developer, cache_dir=tmp_path or CACHE)
    return TestClient(create_app(services=build_services(
        settings, analyzer_backend=backend, embedder=embedder, use_openai=False)))


# --------------------------------------------------------------------------- Umschaltung per Umgebungsvariable
@pytest.mark.parametrize("value, expected", [
    (None, False), ("", False), ("false", False), ("0", False), ("banane", False),
    ("true", True), ("TRUE", True), (" 1 ", True), ("yes", True), ("on", True)])
def test_developer_mode_is_read_from_environment(monkeypatch, value, expected):
    monkeypatch.setattr("backend.config._load_dotenv", lambda path: None)
    monkeypatch.delenv("DEVELOPER_MODE", raising=False)
    if value is not None:
        monkeypatch.setenv("DEVELOPER_MODE", value)
    assert load_settings().developer_mode is expected


def test_dotenv_ignores_inline_comments(tmp_path, monkeypatch):
    from backend.config import _load_dotenv
    env = tmp_path / ".env"
    env.write_text('DEVELOPER_MODE=true     # Entwicklersicht\nOPENAI_MODEL="a # b"\n', encoding="utf-8")
    monkeypatch.delenv("DEVELOPER_MODE", raising=False)
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    _load_dotenv(env)
    import os
    assert os.environ["DEVELOPER_MODE"] == "true" and os.environ["OPENAI_MODEL"] == "a # b"
    monkeypatch.delenv("DEVELOPER_MODE")
    monkeypatch.delenv("OPENAI_MODEL")


def test_default_view_is_user_view():
    assert Settings().developer_mode is False


def test_health_reports_view_mode(tmp_path):
    assert _client(False, tmp_path=tmp_path).get("/api/health").json()["developer_mode"] is False
    assert _client(True, tmp_path=tmp_path).get("/api/health").json()["developer_mode"] is True


# --------------------------------------------------------------------------- Anforderungsanalyse
def test_user_view_ignores_rules_choice_and_uses_llm(tmp_path):
    backend = FakeBackend(result=_llm())
    r = _client(False, backend=backend, tmp_path=tmp_path).post("/api/analyze", json={"question": Q, "method": "rules"})
    assert r.status_code == 200 and r.json()["analysis_mode"] == "llm" and backend.calls == 1


def test_developer_view_keeps_manual_rules_choice(tmp_path):
    backend = FakeBackend(result=_llm())
    c = _client(True, backend=backend, tmp_path=tmp_path)
    rules = c.post("/api/analyze", json={"question": Q, "method": "rules"}).json()
    assert rules["analysis_mode"] == "rule_based" and not rules["notices"] and backend.calls == 0
    assert c.post("/api/analyze", json={"question": Q, "method": "llm"}).json()["analysis_mode"] == "llm"
    assert backend.calls == 1


def test_user_view_falls_back_to_rules_without_key(tmp_path):
    p = _client(False, tmp_path=tmp_path).post("/api/analyze", json={"question": Q}).json()
    assert p["analysis_mode"] == "rule_based" and p["notices"]


def test_user_view_falls_back_to_rules_when_llm_fails(tmp_path):
    backend = FakeBackend(error=RuntimeError("boom sk-secret"))
    r = _client(False, backend=backend, tmp_path=tmp_path).post("/api/analyze", json={"question": Q})
    assert r.status_code == 200 and r.json()["analysis_mode"] == "rule_based" and r.json()["notices"]
    assert "secret" not in r.text and backend.calls == 1


def test_user_view_stream_uses_llm_and_falls_back(tmp_path):
    ok = FakeBackend(result=_llm())
    r = _client(False, backend=ok, tmp_path=tmp_path).post("/api/analyze/stream", json={"question": Q, "method": "rules"})
    assert json.loads(r.text.splitlines()[-1])["data"]["analysis_mode"] == "llm" and ok.calls == 1
    r = _client(False, tmp_path=tmp_path).post("/api/analyze/stream", json={"question": Q, "method": "rules"})
    last = json.loads(r.text.splitlines()[-1])
    assert last["type"] == "final" and last["data"]["analysis_mode"] == "rule_based" and last["data"]["notices"]


# --------------------------------------------------------------------------- Datensatzsuche
def _profile(c: TestClient) -> dict:
    return c.post("/api/analyze", json={"question": Q, "method": "rules"}).json()


def test_user_view_uses_hybrid_search_even_if_bm25_is_requested(tmp_path):
    c = _client(False, embedder=FakeEmbedder(), tmp_path=tmp_path)
    for options in ({"search_method": "bm25"}, {"search_method": "embedding"}, {}):
        r = c.post("/api/recommend", json={"profile": _profile(c), "options": options}).json()
        assert r["search_mode"] == "hybrid" and r["datasets"]
        assert {"keywords", "semantic"} <= {m for d in r["datasets"] for m in d["found_by"]}
    assert c.post("/api/search", json={"profile": _profile(c), "options": {"search_method": "bm25"}}).json()["search_mode"] == "hybrid"


def test_developer_view_keeps_manual_search_choice(tmp_path):
    c = _client(True, embedder=FakeEmbedder(), tmp_path=tmp_path)
    modes = {m: c.post("/api/recommend", json={"profile": _profile(c), "options": {"search_method": m}}).json()["search_mode"]
             for m in ("bm25", "embedding", "hybrid")}
    assert modes == {"bm25": "keywords_only", "embedding": "semantic_only", "hybrid": "hybrid"}


def test_user_view_falls_back_to_bm25_without_embeddings(tmp_path):
    c = _client(False, tmp_path=tmp_path)
    r = c.post("/api/recommend", json={"profile": _profile(c)}).json()
    assert r["search_mode"] == "keywords_only" and r["datasets"] and r["notices"]


def test_user_view_falls_back_to_bm25_when_embeddings_fail(tmp_path):
    c = _client(False, embedder=BrokenEmbedder(), tmp_path=tmp_path)
    r = c.post("/api/recommend", json={"profile": _profile(c)}).json()
    assert r["search_mode"] == "keywords_only" and r["datasets"] and r["notices"]
    assert "secret" not in json.dumps(r)


def test_both_views_return_identical_results_for_same_methods(tmp_path):
    user = _client(False, tmp_path=tmp_path)
    dev = _client(True, tmp_path=tmp_path)
    profile = _profile(user)
    a = user.post("/api/recommend", json={"profile": profile}).json()
    b = dev.post("/api/recommend", json={"profile": profile, "options": {"search_method": "hybrid"}}).json()
    assert a == b


# --------------------------------------------------------------------------- Frontend (ohne Änderung umschaltbar)
def test_frontend_reads_view_mode_from_backend_only():
    js = {p.name: p.read_text(encoding="utf-8") for p in (ROOT / "frontend" / "js").glob("*.js")}
    assert "developer_mode" in js["main.js"]
    assert not any(k in "".join(js.values()) for k in ("location.search", "localStorage", "sessionStorage"))
