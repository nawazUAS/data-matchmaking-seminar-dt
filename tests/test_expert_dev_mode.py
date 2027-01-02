"""DEV-Modus (`EXPERT_TEST_MODE_DEV`): reale Aufzeichnung, Freigabe, Unveränderlichkeit und FINAL-Veröffentlichung."""

from __future__ import annotations

import json
import sqlite3

import pytest

from backend.expert_test.workflow import STEP_IDS
from tests.expert_support import (
    ADMIN, TOKEN, CountingBackend, analyze, case_ids, client, publish, record_run, run_headers,
)
from tests.test_backend_requirements_and_analyzer import FakeBackend


def _doc(c, recording_id) -> dict:
    res = c.get(f"/api/expert/dev/runs/{recording_id}", headers=ADMIN)
    assert res.status_code == 200, res.text
    return res.json()


def _new_run(c, case_id) -> str:
    res = c.post("/api/expert/dev/runs", json={"case_id": case_id}, headers=ADMIN)
    assert res.status_code == 200, res.text
    return res.json()["recording_id"]


def _step(doc, step_id) -> dict:
    return next(s for s in doc["steps"] if s["step_id"] == step_id)


# --------------------------------------------------------------------------- Zugang und Abgrenzung
def test_dev_mode_health_and_admin_protection(tmp_path):
    c = client(tmp_path, "dev")
    health = c.get("/api/health").json()
    assert health["expert_mode"] == "dev" and health["expert_test_mode"] is True
    assert c.get("/api/expert/state").status_code == 404  # FINAL-Routen gibt es nur im FINAL-Modus
    for method, url in (("get", "/api/expert/dev/cases"), ("post", "/api/expert/dev/runs"),
                        ("get", "/api/expert/dev/runs"), ("get", "/api/expert/dev/export"),
                        ("get", "/api/expert/dev/final/overview"), ("post", "/api/expert/dev/final/publish")):
        assert getattr(c, method)(url).status_code == 403, url
        assert getattr(c, method)(url, headers={"X-Admin-Token": "falsch"}).status_code == 403, url
    assert c.get(f"/api/expert/dev/cases?token={TOKEN}").status_code == 403  # nie per URL


def test_dev_direct_analyze_and_search_are_blocked_and_workflow_needs_admin_and_run(tmp_path):
    c = client(tmp_path, "dev")
    assert c.post("/api/analyze", json={"question": "Kreditvergabe deutscher Banken"}, headers=ADMIN).status_code == 403
    assert c.post("/api/search", json={"profile": {"research_question": "Kreditvergabe deutscher Banken"}},
                  headers=ADMIN).status_code == 403
    body = {"question": "Kreditvergabe deutscher Banken"}
    assert c.post("/api/analyze/stream", json=body).status_code == 403  # ohne Token
    assert c.post("/api/analyze/stream", json=body, headers=ADMIN).status_code == 409  # ohne Durchlauf
    assert c.post("/api/analyze/stream", json=body, headers={**ADMIN, "X-Expert-Run": "gibtsnicht"}).status_code == 409


def test_unknown_case_is_rejected(tmp_path):
    c = client(tmp_path, "dev")
    assert c.post("/api/expert/dev/runs", json={"case_id": "GT_999"}, headers=ADMIN).status_code == 409


def test_cases_overview_lists_the_ten_cases_with_their_runs(tmp_path):
    c = client(tmp_path, "dev")
    ids = case_ids(c)
    assert len(ids) == 10
    record_run(c, ids[0], approve=False)
    cases = c.get("/api/expert/dev/cases", headers=ADMIN).json()["cases"]
    assert len(cases[0]["runs"]) == 1 and cases[1]["runs"] == [] and cases[0]["question"]


# --------------------------------------------------------------------------- Aufzeichnung
def test_full_run_records_all_six_steps_with_real_results(tmp_path):
    c = client(tmp_path, "dev")
    case_id = case_ids(c)[0]
    doc = _doc(c, record_run(c, case_id, approve=False))
    assert [s["step_id"] for s in doc["steps"]] == list(STEP_IDS)
    assert all(s["status"] == "ok" and s["started_at"] and s["completed_at"] for s in doc["steps"])
    assert doc["status"] == "completed" and doc["approval"] == "draft" and doc["run_id"] == "run_001"
    assert doc["gt_case_id"] == case_id and doc["content_hash"] and doc["schema_version"] == 1
    question = _step(doc, "research_question")["output"]["question"]
    assert doc["research_question"] == question
    derivation = _step(doc, "requirements_derivation")
    assert derivation["input"]["method"] == "llm" and derivation["output"]["profile"]["research_question"] == question
    search = _step(doc, "dataset_search")["output"]
    assert search["datasets"] and search["trace"]["keyword_ranking"] and search["trace"]["method_effective"]
    response = _step(doc, "result_output")["output"]["response"]
    assert response["datasets"] == search["datasets"]
    assert doc["final_recommendation"] == response["primary_recommendation"]
    combination = _step(doc, "combination")["output"]
    assert combination["primary_recommendation"] == response["primary_recommendation"]
    assert "candidates" in combination and "rejected" in combination
    assert doc["configuration"]["search_method"] == "hybrid"


def test_llm_stream_is_recorded_with_deltas_and_timing(tmp_path):
    c = client(tmp_path, "dev")
    doc = _doc(c, record_run(c, case_ids(c)[0], approve=False))
    events = _step(doc, "requirements_derivation")["events"]
    assert [e["type"] for e in events] == ["llm_request_started", "llm_delta", "preview", "llm_final"]
    assert events[1]["data"]["delta"].startswith('{"research_subjects"') and events[2]["data"]["research_subjects"]
    assert all(isinstance(e["t_ms"], int) and e["at"] for e in events)
    assert [e["t_ms"] for e in events] == sorted(e["t_ms"] for e in events)


def test_llm_failure_is_recorded_as_class_name_only(tmp_path):
    c = client(tmp_path, "dev", backend=FakeBackend(error=RuntimeError("geheime Details")))
    doc = _doc(c, record_run(c, case_ids(c)[0], approve=False))  # Regelfallback des Analyzers
    events = _step(doc, "requirements_derivation")["events"]
    assert [e["type"] for e in events] == ["llm_request_started", "llm_error"]
    assert events[1]["data"] == {"error_class": "RuntimeError"} and "geheim" not in json.dumps(doc)


def test_each_step_is_persisted_immediately_and_incomplete_runs_can_resume(tmp_path):
    backend = CountingBackend()
    c = client(tmp_path, "dev", backend=backend)
    rid = _new_run(c, case_ids(c)[0])
    assert [s["status"] for s in _doc(c, rid)["steps"]] == ["ok"] + ["pending"] * 5
    profile = analyze(c, rid)[-1]["data"]
    doc = _doc(c, rid)  # Schritt 2 steht sofort in der Datenbank, der Durchlauf ist noch offen
    assert [s["status"] for s in doc["steps"]] == ["ok", "ok"] + ["pending"] * 4 and doc["status"] == "in_progress"
    assert c.post(f"/api/expert/dev/runs/{rid}/approve", headers=ADMIN).status_code == 409  # unvollständig
    restarted = client(tmp_path, "dev", backend=backend)  # Abbruch und Neustart des Servers
    state = restarted.get(f"/api/expert/dev/runs/{rid}/state", headers=ADMIN).json()
    assert state["phase"] == "profile" and state["profile"] == profile
    assert analyze(restarted, rid)[-1]["data"] == profile and backend.stream_calls == 1  # kein zweiter LLM-Aufruf
    assert restarted.post("/api/recommend", json={"profile": profile}, headers=run_headers(rid)).status_code == 200
    assert _doc(restarted, rid)["status"] == "completed"


def test_failed_attempt_is_kept_and_does_not_block_a_retry(tmp_path):
    c = client(tmp_path, "dev")
    rid = _new_run(c, case_ids(c)[0])
    profile = analyze(c, rid)[-1]["data"]
    original = c.app.state.services.recommender.recommend

    def boom(*_a, **_k):
        raise RuntimeError("geheime Details")

    c.app.state.services.recommender.recommend = boom
    res = c.post("/api/recommend", json={"profile": profile}, headers=run_headers(rid))
    assert res.status_code == 500 and "geheim" not in res.text
    doc = _doc(c, rid)
    assert doc["status"] == "in_progress" and doc["failed_attempts"][0]["step_id"] == "dataset_search"
    assert "geheim" not in json.dumps(doc)
    c.app.state.services.recommender.recommend = original
    assert c.post("/api/recommend", json={"profile": profile}, headers=run_headers(rid)).status_code == 200
    doc = _doc(c, rid)
    assert doc["status"] == "completed" and len(doc["failed_attempts"]) == 1


def test_recommend_needs_the_recorded_profile_and_uses_fixed_parameters(tmp_path):
    c = client(tmp_path, "dev")
    rid = _new_run(c, case_ids(c)[0])
    assert c.post("/api/recommend", json={"profile": {}}, headers=run_headers(rid)).status_code in (409, 422)
    profile = analyze(c, rid)[-1]["data"]
    seen = []
    original = c.app.state.services.recommender.recommend

    def spy(profile, filters, options, trace=None):
        seen.append((profile, filters, options))
        return original(profile, filters, options, trace=trace)

    c.app.state.services.recommender.recommend = spy
    changed = {**profile, "search_terms": ["manipuliert"]}
    res = c.post("/api/recommend", json={"profile": changed, "options": {"search_method": "bm25"}},
                 headers=run_headers(rid))
    assert res.status_code == 200
    used, filters, options = seen[0]
    assert options.search_method == "hybrid" and filters.assume_open_end_ongoing is True
    assert used.model_dump(mode="json") == profile


def test_same_case_can_be_recorded_repeatedly_without_overwriting(tmp_path):
    c = client(tmp_path, "dev")
    case_id = case_ids(c)[0]
    first = record_run(c, case_id, approve=False)
    before = _doc(c, first)
    second = record_run(c, case_id, approve=False)
    assert first != second and _doc(c, second)["run_id"] == "run_002"
    assert _doc(c, first) == before
    runs = c.get(f"/api/expert/dev/runs?case_id={case_id}", headers=ADMIN).json()["runs"]
    assert [r["run_id"] for r in runs] == ["run_001", "run_002"]
    assert c.get("/api/expert/dev/runs?approval=approved", headers=ADMIN).json()["runs"] == []


def test_download_is_the_complete_json_document(tmp_path):
    c = client(tmp_path, "dev")
    rid = record_run(c, case_ids(c)[0], approve=False)
    res = c.get(f"/api/expert/dev/runs/{rid}/download", headers=ADMIN)
    assert "attachment" in res.headers["content-disposition"] and res.json() == _doc(c, rid)
    assert c.get(f"/api/expert/dev/runs/{rid}/download").status_code == 403


# --------------------------------------------------------------------------- Freigabe
def test_approval_freezes_the_run(tmp_path):
    c = client(tmp_path, "dev")
    rid = record_run(c, case_ids(c)[0])
    doc = _doc(c, rid)
    assert doc["approval"] == "approved" and doc["approved_at"]
    assert c.post(f"/api/expert/dev/runs/{rid}/approve", headers=ADMIN).status_code == 409
    assert c.post(f"/api/expert/dev/runs/{rid}/discard", headers=ADMIN).status_code == 409
    assert c.post("/api/analyze/stream", json={"question": "Kreditvergabe deutscher Banken"},
                  headers=run_headers(rid)).status_code == 409
    with sqlite3.connect(tmp_path / "expert.sqlite3") as db:
        for sql in ("UPDATE recordings SET status = 'failed'", "DELETE FROM recordings",
                    "UPDATE recording_steps SET document_json = '{}'", "DELETE FROM recording_steps",
                    "INSERT INTO recording_steps (recording_id, seq, step_id, status, started_at, completed_at, "
                    f"document_json) VALUES ('{rid}', 99, 'x', 'ok', 't', 't', '{{}}')"):
            with pytest.raises(sqlite3.DatabaseError):
                db.execute(sql)
    assert _doc(c, rid) == doc


def test_discarded_run_is_not_approvable_and_not_selectable(tmp_path):
    c = client(tmp_path, "dev")
    case_id = case_ids(c)[0]
    rid = record_run(c, case_id, approve=False)
    assert c.post(f"/api/expert/dev/runs/{rid}/discard", headers=ADMIN).json()["approval"] == "discarded"
    assert c.post(f"/api/expert/dev/runs/{rid}/approve", headers=ADMIN).status_code == 409
    preview = c.post("/api/expert/dev/final/preview", headers=ADMIN,
                     json={"selection": [{"case_id": case_id, "recording_id": rid}]}).json()
    assert preview["valid"] is False and _doc(c, rid)["approval"] == "discarded"


# --------------------------------------------------------------------------- FINAL-Zusammenstellung
def test_final_overview_lists_only_approved_runs_per_case(tmp_path):
    c = client(tmp_path, "dev")
    ids = case_ids(c)
    approved = record_run(c, ids[0])
    record_run(c, ids[0], approve=False)
    overview = c.get("/api/expert/dev/final/overview", headers=ADMIN).json()
    assert [r["recording_id"] for r in overview["cases"][0]["approved_runs"]] == [approved]
    assert overview["versions"] == []


def test_selection_is_validated_before_publishing(tmp_path):
    c = client(tmp_path, "dev")
    a, b = case_ids(c)[:2]
    ra, rb = record_run(c, a), record_run(c, b)
    draft = record_run(c, a, approve=False)
    unfinished = _new_run(c, b)

    def preview(selection):
        return c.post("/api/expert/dev/final/preview", headers=ADMIN, json={"selection": [
            {"case_id": x, "recording_id": y} for x, y in selection]}).json()

    assert preview([(a, ra), (b, rb)])["valid"] is True
    assert preview([(a, ra), (b, rb)])["content_hash"]
    assert preview([])["valid"] is False
    assert preview([(a, draft)])["valid"] is False  # nicht freigegeben
    assert preview([(b, unfinished)])["valid"] is False  # unvollständig
    assert preview([(a, rb)])["valid"] is False  # Fall und Durchlauf passen nicht zusammen
    assert preview([(a, ra), (a, ra)])["valid"] is False  # doppelter Fall
    assert preview([("GT_999", ra)])["valid"] is False
    res = c.post("/api/expert/dev/final/publish", headers=ADMIN,
                 json={"selection": [{"case_id": a, "recording_id": draft}], "label": "x"})
    assert res.status_code == 409
    assert c.get("/api/expert/dev/final/overview", headers=ADMIN).json()["versions"] == []


def test_publish_creates_immutable_versions_with_order_and_excluded_cases(tmp_path):
    c = client(tmp_path, "dev")
    ids = case_ids(c)
    runs = {i: record_run(c, i) for i in ids[:3]}
    first = publish(c, [(ids[2], runs[ids[2]]), (ids[0], runs[ids[0]])], "Erste")  # Fall 2 ausgeschlossen, umgeordnet
    assert first["version"] == 1 and first["case_count"] == 2 and first["label"] == "Erste"
    assert [x["case_id"] for x in first["cases"]] == [ids[2], ids[0]]
    file_v1 = tmp_path / "final" / "final_v001.json"
    content_v1 = file_v1.read_text(encoding="utf-8")
    newer = record_run(c, ids[0])  # neuer freigegebener Durchlauf ändert Version 1 nicht
    second = publish(c, [(ids[0], newer), (ids[1], runs[ids[1]])], "Zweite")
    assert second["version"] == 2 and [x["case_id"] for x in second["cases"]] == [ids[0], ids[1]]
    assert file_v1.read_text(encoding="utf-8") == content_v1 and (tmp_path / "final" / "final_v002.json").exists()
    download = c.get("/api/expert/dev/final/versions/1/download", headers=ADMIN).json()
    assert download == json.loads(content_v1) and download["cases"][0]["recording"]["approval"] == "approved"
    assert c.get("/api/expert/dev/final/versions/9/download", headers=ADMIN).status_code == 409
    assert [v["version"] for v in c.get("/api/expert/dev/final/overview", headers=ADMIN).json()["versions"]] == [1, 2]


def test_running_sessions_keep_their_version_after_a_new_publication(tmp_path):
    dev = client(tmp_path, "dev")
    ids = case_ids(dev)
    runs = {i: record_run(dev, i) for i in ids[:2]}
    publish(dev, [(ids[0], runs[ids[0]]), (ids[1], runs[ids[1]])], "v1")
    final = client(tmp_path, "final")
    assert final.post("/api/expert/session").json()["total"] == 2
    publish(dev, [(ids[0], runs[ids[0]])], "v2")
    restarted = client(tmp_path, "final")
    restarted.cookies.set("expert_session", final.cookies.get("expert_session"))
    assert restarted.get("/api/expert/state").json()["total"] == 2  # bleibt auf Version 1
    assert restarted.post("/api/expert/session", json=None).json()["total"] == 2
    fresh = client(tmp_path, "final")
    assert fresh.post("/api/expert/session").json()["total"] == 1  # neue Sessions: jüngste Version


def test_dev_export_contains_runs_and_versions(tmp_path):
    c = client(tmp_path, "dev")
    ids = case_ids(c)
    rid = record_run(c, ids[0])
    publish(c, [(ids[0], rid)])
    res = c.get("/api/expert/dev/export", headers=ADMIN)
    data = res.json()
    assert "attachment" in res.headers["content-disposition"]
    assert [r["recording_id"] for r in data["runs"]] == [rid] and data["versions"][0]["version"] == 1
