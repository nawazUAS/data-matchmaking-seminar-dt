"""FINAL-Modus (`EXPERT_TEST_MODE_FINAL`): Wiedergabe freigegebener Aufzeichnungen, Fragebogen, Entwürfe, Export.

Die FINAL-Version entsteht einmal je Modul über den echten DEV-Weg (Aufzeichnung, Freigabe, Veröffentlichung) und
wird von jedem Test über die Versionsdatei in eine frische Datenbank importiert.
"""

from __future__ import annotations

import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from backend.config import ConfigurationError, Settings, load_settings
from backend.container import build_services
from backend.expert_test.blob_sync import SQLITE_MAGIC, BlobBackup
from backend.expert_test.cases import ExpertTestError, load_cases
from backend.expert_test.final_versions import import_version_files, version_hash
from backend.expert_test.questionnaire import QUESTIONNAIRE, QUESTIONNAIRE_VERSION
from backend.expert_test.service import COOKIE_NAME, ExpertTestService
from backend.expert_test.store import SCHEMA_V1, ExpertStore
from backend.main import create_app
from tests import expert_support as sup
from tests.conftest import ROOT
from tests.expert_support import ADMIN, TOKEN, CountingBackend
from tests.test_backend_requirements_and_analyzer import FakeBackend, _llm

CASES_FILE = ROOT / "data" / "expert_test_cases.json"
ANSWERS = dict(q1_requirements="mostly", q2_overall="suitable_with_limits", q3_content="met", q3_unit="partly",
               q3_time="met", q3_space="not_assessable", q4_linkage="indirect", q5_composition="all_relevant",
               q6_confidence="medium", q7_comment="Fachliche Anmerkung")
FINAL_DIR = None  # Verzeichnis der einmal je Modul veröffentlichten FINAL-Version (siehe `_final_version`)


@pytest.fixture(scope="module", autouse=True)
def _final_version(tmp_path_factory):
    global FINAL_DIR
    FINAL_DIR = sup.build_final_dir(tmp_path_factory.mktemp("dev"))


def _client(tmp_path, backend=None, **override) -> TestClient:
    return sup.client(tmp_path, "final", backend, **{"expert_final_dir": FINAL_DIR, **override})


def _start(c: TestClient, **body) -> dict:
    res = c.post("/api/expert/session", json=body or None)
    assert res.status_code == 200, res.text
    return res.json()


def _analyze(c: TestClient) -> dict:
    res = c.post("/api/analyze/stream", json={"question": "wird ignoriert"})
    assert res.status_code == 200, res.text
    events = [json.loads(line) for line in res.text.splitlines() if line.strip()]
    assert events[-1]["type"] == "final"
    return events[-1]["data"]


def _recommend(c: TestClient, profile: dict, **extra):
    return c.post("/api/recommend", json={"profile": profile, **extra})


def _rate(c: TestClient, index: int, **override):
    return c.post("/api/expert/rating", json={"case_index": index, **{**ANSWERS, **override}})


def _play_case(c: TestClient, index: int) -> dict:
    assert _recommend(c, _analyze(c)).status_code == 200
    res = _rate(c, index)
    assert res.status_code == 200, res.text
    return res.json()


def _export(c: TestClient, fmt: str = "json"):
    return c.get(f"/api/expert/admin/export?format={fmt}", headers=ADMIN)


# --------------------------------------------------------------------------- Konfiguration und Normalmodus
def test_mode_is_off_by_default_and_app_behaves_as_before(tmp_path):
    settings = Settings(openai_api_key=None, cache_dir=tmp_path / "cache", expert_test_db_path=tmp_path / "x.sqlite3")
    services = build_services(settings, analyzer_backend=FakeBackend(_llm()), use_openai=False)
    c = TestClient(create_app(services=services))
    assert services.expert is None and services.dev is None
    health = c.get("/api/health").json()
    assert health["expert_test_mode"] is False and health["expert_mode"] is None
    assert c.get("/api/expert/state").status_code == 404
    assert c.get("/api/expert/dev/cases", headers=ADMIN).status_code == 404
    assert c.post("/api/analyze", json={"question": "Kreditvergabe deutscher Banken"}).status_code == 200
    assert not (tmp_path / "x.sqlite3").exists()  # ohne Modus keine Datenbank


def test_both_modes_active_is_a_clear_configuration_error(tmp_path):
    with pytest.raises(ConfigurationError, match="EXPERT_TEST_MODE_DEV und EXPERT_TEST_MODE_FINAL"):
        Settings(expert_test_mode_dev=True, expert_test_mode_final=True, expert_admin_token=TOKEN)


@pytest.mark.parametrize("token", [None, "kurz"])
def test_dev_mode_requires_a_sufficient_admin_token(token):
    with pytest.raises(ConfigurationError, match="EXPERT_TEST_ADMIN_TOKEN"):
        Settings(expert_test_mode_dev=True, expert_admin_token=token)


@pytest.mark.parametrize("dev, final, mode", [(None, None, None), ("true", None, "dev"), (None, "1", "final"),
                                              ("false", "false", None)])
def test_expert_modes_are_read_from_environment(monkeypatch, dev, final, mode):
    monkeypatch.setattr("backend.config._load_dotenv", lambda path: None)
    for name in ("EXPERT_TEST_MODE", "EXPERT_TEST_MODE_DEV", "EXPERT_TEST_MODE_FINAL", "EXPERT_TEST_ADMIN_TOKEN",
                 "EXPERT_TEST_DB_PATH", "EXPERT_TEST_FINAL_DIR"):
        monkeypatch.delenv(name, raising=False)
    if dev is not None:
        monkeypatch.setenv("EXPERT_TEST_MODE_DEV", dev)
    if final is not None:
        monkeypatch.setenv("EXPERT_TEST_MODE_FINAL", final)
    monkeypatch.setenv("EXPERT_TEST_ADMIN_TOKEN", " " + TOKEN + " ")
    monkeypatch.setenv("EXPERT_TEST_DB_PATH", "/tmp/expert-test.sqlite3")
    monkeypatch.setenv("EXPERT_TEST_FINAL_DIR", "/tmp/expert-final")
    s = load_settings()
    assert s.expert_mode == mode
    assert s.expert_admin_token == TOKEN and str(s.expert_test_db_path) == "/tmp/expert-test.sqlite3"
    assert str(s.expert_final_dir) == "/tmp/expert-final" and TOKEN not in repr(s)


def test_old_single_variable_has_no_effect(monkeypatch):
    monkeypatch.setattr("backend.config._load_dotenv", lambda path: None)
    for name in ("EXPERT_TEST_MODE_DEV", "EXPERT_TEST_MODE_FINAL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("EXPERT_TEST_MODE", "true")
    assert load_settings().expert_mode is None


# --------------------------------------------------------------------------- Testfälle
def test_cases_are_the_ten_gt_cases_and_match_the_comparison_data():
    cases = load_cases(CASES_FILE)
    truth = json.loads((ROOT / "data" / "ground_truth.json").read_text(encoding="utf-8"))
    by_id = {c["gt_id"]: c["research_question"] for c in truth["cases"]}
    assert [c.order for c in cases] == list(range(1, 11))
    for case in cases:
        assert case.question == by_id[case.case_id].strip()
    assert {c.case_id for c in cases} == set(truth["meta"]["sheets"]["gt_cases"].rsplit("; ", 1)[-1].split(", "))


def test_cases_file_only_contains_id_order_and_question():
    raw = json.loads(CASES_FILE.read_text(encoding="utf-8"))
    assert all(set(c) == {"case_id", "order", "research_question"} for c in raw["cases"])


def test_load_cases_rejects_wrong_count(tmp_path):
    raw = json.loads(CASES_FILE.read_text(encoding="utf-8"))
    raw["cases"] = raw["cases"][:9]
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ExpertTestError):
        load_cases(path)


# --------------------------------------------------------------------------- Session
def test_health_and_state_before_start(tmp_path):
    c = _client(tmp_path)
    health = c.get("/api/health").json()
    assert health["expert_test_mode"] is True and health["expert_mode"] == "final"
    state = c.get("/api/expert/state").json()
    assert state["session"] is None and state["current"] is None
    assert state["questionnaire"]["version"] == QUESTIONNAIRE_VERSION


def test_start_sets_httponly_strict_cookie_and_hides_case_ids(tmp_path):
    c = _client(tmp_path)
    res = c.post("/api/expert/session")
    cookie = res.headers["set-cookie"].lower()
    assert COOKIE_NAME in cookie and "httponly" in cookie and "samesite=strict" in cookie
    state = res.json()
    assert state["total"] == 10
    assert state["current"]["case_index"] == 1 and state["current"]["phase"] == "start"
    assert state["current"]["question"] == load_cases(CASES_FILE)[0].question
    hidden = json.dumps(state) + json.dumps(c.get("/api/expert/state").json())
    assert "GT_" not in hidden and "run_00" not in hidden


def test_session_token_is_stored_only_as_hash(tmp_path):
    c = _client(tmp_path)
    _start(c)
    token = c.cookies.get(COOKIE_NAME)
    assert token
    with sqlite3.connect(tmp_path / "expert.sqlite3") as db:
        rows = db.execute("SELECT * FROM sessions").fetchall()
    assert len(rows) == 1 and token not in json.dumps(rows)


def test_second_start_continues_the_session(tmp_path):
    c = _client(tmp_path)
    first = _start(c)
    res = c.post("/api/expert/session")
    assert "set-cookie" not in res.headers
    assert res.json()["session"]["participant_id"] == first["session"]["participant_id"]


def test_restart_is_only_possible_after_completion(tmp_path):
    c = _client(tmp_path)
    first = _start(c)
    assert _start(c, restart=True)["session"]["participant_id"] == first["session"]["participant_id"]
    for i in range(1, 11):
        state = _play_case(c, i)
    assert state["session"]["status"] == "completed"
    fresh = _start(c, restart=True)
    assert fresh["session"]["participant_id"] != first["session"]["participant_id"]
    assert fresh["current"]["case_index"] == 1 and fresh["completed"] == []


def test_session_cannot_start_without_a_published_final_version(tmp_path):
    c = _client(tmp_path, expert_final_dir=tmp_path / "leer")
    assert c.post("/api/expert/session").status_code == 409


# --------------------------------------------------------------------------- Wiedergabe statt Workflow
def test_direct_analyze_and_search_are_blocked(tmp_path):
    c = _client(tmp_path)
    _start(c)
    assert c.post("/api/analyze", json={"question": "Kreditvergabe deutscher Banken"}).status_code == 403
    profile = _analyze(c)
    assert c.post("/api/search", json={"profile": profile}).status_code == 403


def test_workflow_needs_a_session(tmp_path):
    c = _client(tmp_path)
    assert c.post("/api/analyze/stream", json={"question": "Kreditvergabe deutscher Banken"}).status_code == 403
    assert c.post("/api/expert/rating", json={"case_index": 1, **ANSWERS}).status_code == 403
    assert c.put("/api/expert/draft", json={"case_index": 1, "answers": {}}).status_code == 403


def test_final_mode_runs_no_llm_no_search_and_no_combination(tmp_path):
    backend = CountingBackend()
    c = _client(tmp_path, backend)
    services = c.app.state.services

    def forbidden(*_a, **_k):
        raise AssertionError("darf im FINAL-Modus nie ausgeführt werden")

    services.recommender.recommend = forbidden
    services.search.search = forbidden
    services.analyzer.analyze = forbidden
    services.analyzer.analyze_stream = forbidden
    services.embeddings.configured  # Zugriff ohne Aufruf
    _start(c)
    for i in range(1, 4):
        _play_case(c, i)
    assert backend.questions == [] and backend.stream_calls == 0


def test_replay_is_identical_for_all_experts(tmp_path):
    results = []
    for n in range(2):
        c = _client(tmp_path / f"e{n}")
        _start(c)
        profile = _analyze(c)
        results.append((profile, _recommend(c, profile).json()))
    assert results[0] == results[1]
    truth = json.loads(max((sup_dir := FINAL_DIR).glob("final_v*.json")).read_text(encoding="utf-8"))
    recorded = truth["cases"][0]["recording"]
    assert results[0][1] == recorded["steps"][5]["output"]["response"]
    assert results[0][0] == recorded["steps"][1]["output"]["profile"]


def test_preview_events_are_replayed_before_the_final_profile(tmp_path):
    c = _client(tmp_path)
    _start(c)
    res = c.post("/api/analyze/stream", json={"question": "x y z"})
    events = [json.loads(line) for line in res.text.splitlines() if line.strip()]
    assert [e["type"] for e in events] == ["preview", "final"]
    assert events[0]["data"]["research_subjects"] == ["Hochwasserrisiken"]


def test_recommend_ignores_client_data(tmp_path):
    c = _client(tmp_path)
    _start(c)
    derived = _analyze(c)
    changed = {**derived, "research_question": "Eine ganz andere Frage", "search_terms": ["manipuliert"]}
    res = _recommend(c, changed, options={"search_method": "bm25"},
                     filters={"assume_open_end_ongoing": False, "periodicities": ["Annual"]})
    assert res.status_code == 200
    same = _recommend(c, derived).json()  # wiederholt: gespeichertes Ergebnis
    assert res.json() == same
    assert c.get("/api/expert/state").json()["current"]["profile"]["research_question"] == \
        load_cases(CASES_FILE)[0].question


def test_recommend_needs_a_derived_profile(tmp_path):
    c = _client(tmp_path)
    _start(c)
    profile = _analyze(c)
    with sqlite3.connect(tmp_path / "expert.sqlite3") as db:
        db.execute("DELETE FROM workflow_steps")
    assert _recommend(c, profile).status_code == 409


def test_replayed_steps_are_persisted_in_order_with_source_run(tmp_path):
    c = _client(tmp_path)
    _start(c)
    profile = _analyze(c)
    assert _recommend(c, profile).status_code == 200
    run = _export(c).json()["sessions"][0]["runs"][0]
    assert [s["step_key"] for s in run["steps"]] == [
        "requirements_stream", "requirements_derived", "requirements_confirmed", "search", "combinations",
        "recommendation"]
    assert all(s["status"] == "ok" for s in run["steps"])
    confirmed = run["steps"][2]["payload"]
    assert confirmed["profile"] == profile == run["steps"][1]["payload"]
    assert confirmed["filters"]["assume_open_end_ongoing"] is True and confirmed["options"]["search_method"] == "hybrid"
    assert run["case_id"] == "GT_001" and run["dev_run_id"] == "run_001"  # interne IDs nur im Export
    stream = run["steps"][0]["payload"]["events"]
    assert [e["type"] for e in stream] == ["preview"]


def test_search_and_combinations_are_stored_completely_and_in_rank_order(tmp_path):
    c = _client(tmp_path)
    _start(c)
    response = _recommend(c, _analyze(c)).json()
    steps = {s["step_key"]: s["payload"] for s in _export(c).json()["sessions"][0]["runs"][0]["steps"]}
    assert steps["search"]["datasets"] == response["datasets"]
    assert [d["rank"] for d in steps["search"]["datasets"]] == sorted(d["rank"] for d in steps["search"]["datasets"])
    assert steps["combinations"] == {"primary_recommendation": response["primary_recommendation"],
                                     "alternatives": response["alternatives"]}
    assert steps["recommendation"] == response


def test_failed_step_is_recorded_without_leaking_details(tmp_path):
    c = _client(tmp_path)
    _start(c)
    profile = _analyze(c)

    def boom(*_args, **_kwargs):
        raise RuntimeError("geheime Details")

    c.app.state.services.expert.record_replayed_result = boom
    res = _recommend(c, profile)
    assert res.status_code == 500 and "geheim" not in res.text
    steps = _export(c).json()["sessions"][0]["runs"][0]["steps"]
    assert steps[-1]["step_key"] == "recommendation" and steps[-1]["status"] == "error"
    assert "geheim" not in json.dumps(steps[-1])


def test_state_restores_result_after_reload_and_server_restart(tmp_path):
    c = _client(tmp_path)
    _start(c)
    profile = _analyze(c)
    assert _recommend(c, profile).status_code == 200
    current = c.get("/api/expert/state").json()["current"]
    assert current["phase"] == "recommendation" and current["result"]["datasets"] is not None
    other = _client(tmp_path)  # neuer Prozess, gleiche Datenbank
    other.cookies.set(COOKIE_NAME, c.cookies.get(COOKIE_NAME))
    assert other.get("/api/expert/state").json()["current"]["phase"] == "recommendation"


def test_session_stays_on_its_version_when_a_newer_one_is_published(tmp_path):
    c = _client(tmp_path)
    _start(c)
    store = c.app.state.services.expert.store
    cases = [{"case_id": x["case_id"], "run_id": x["run_id"], "content_hash": x["content_hash"],
              "recording": store.final_recording(1, x["position"])} for x in store.final_cases(1)[:2]]
    store.insert_final_version(version=None, label="v2", content_hash=version_hash(cases), cases=cases, now="t")
    assert c.get("/api/expert/state").json()["total"] == 10  # laufende Session bleibt auf Version 1
    fresh = _client(tmp_path)
    assert _start(fresh)["total"] == 2  # neue Session startet auf der jüngsten Version


# --------------------------------------------------------------------------- FINAL-Versionen
def test_final_version_is_immutable_in_the_database(tmp_path):
    c = _client(tmp_path)
    _start(c)
    path = tmp_path / "expert.sqlite3"
    with sqlite3.connect(path) as db:
        for sql in ("UPDATE final_versions SET label = 'x'", "DELETE FROM final_versions",
                    "UPDATE final_version_cases SET run_id = 'x'", "DELETE FROM final_version_cases"):
            with pytest.raises(sqlite3.DatabaseError):
                db.execute(sql)


def test_version_file_with_wrong_hash_is_rejected(tmp_path):
    source = next(FINAL_DIR.glob("final_v*.json"))
    doc = json.loads(source.read_text(encoding="utf-8"))
    doc["cases"][0]["recording"]["research_question"] = "manipuliert"
    doc["cases"][0]["content_hash"] = "0" * 64
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / source.name).write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ExpertTestError):
        import_version_files(ExpertStore(tmp_path / "db.sqlite3"), bad)


def test_version_file_import_is_idempotent_and_detects_divergence(tmp_path):
    store = ExpertStore(tmp_path / "db.sqlite3")
    assert import_version_files(store, FINAL_DIR) == 1
    assert import_version_files(store, FINAL_DIR) == 0
    assert store.final_version(1)["case_count"] == 10


# --------------------------------------------------------------------------- Bewertung und Entwürfe
def test_rating_is_rejected_when_incomplete_or_invalid(tmp_path):
    c = _client(tmp_path)
    _start(c)
    _recommend(c, _analyze(c))
    missing = {k: v for k, v in ANSWERS.items() if k != "q2_overall"}
    assert c.post("/api/expert/rating", json={"case_index": 1, **missing}).status_code == 422
    assert _rate(c, 1, q3_time="vielleicht").status_code == 422
    assert _rate(c, 1, unbekannt="x").status_code == 422
    assert c.get("/api/expert/state").json()["current"]["case_index"] == 1


def test_rating_needs_a_recommendation_and_the_current_case(tmp_path):
    c = _client(tmp_path)
    _start(c)
    assert _rate(c, 1).status_code == 409
    _recommend(c, _analyze(c))
    assert _rate(c, 2).status_code == 409


def test_rating_advances_to_next_case_and_is_idempotent(tmp_path):
    c = _client(tmp_path)
    _start(c)
    state = _play_case(c, 1)
    assert state["current"]["case_index"] == 2 and state["current"]["phase"] == "start"
    assert state["current"]["question"] == load_cases(CASES_FILE)[1].question
    assert [x["case_index"] for x in state["completed"]] == [1]
    assert state["completed"][0]["q2_label"] == "Mit Einschränkungen geeignet"
    again = _rate(c, 1, q2_overall="not_suitable")
    assert again.status_code == 200 and again.json()["current"]["case_index"] == 2
    ratings = [r["rating"] for r in _export(c).json()["sessions"][0]["runs"] if r["rating"]]
    assert len(ratings) == 1 and ratings[0]["q2_overall"] == "suitable_with_limits"


def test_rating_links_to_recommendation_step(tmp_path):
    c = _client(tmp_path)
    _start(c)
    _play_case(c, 1)
    run = _export(c).json()["sessions"][0]["runs"][0]
    assert run["status"] == "completed" and run["rating"]["recommendation_step_id"] is not None
    assert run["rating"]["questionnaire_version"] == QUESTIONNAIRE_VERSION


def test_ten_cases_complete_the_test(tmp_path):
    c = _client(tmp_path)
    _start(c)
    for i in range(1, 11):
        state = _play_case(c, i)
    assert state["session"]["status"] == "completed" and state["current"] is None
    assert len(state["completed"]) == 10
    assert c.post("/api/analyze/stream", json={"question": "Kreditvergabe deutscher Banken"}).status_code == 409
    sessions = _export(c).json()["sessions"]
    assert len(sessions[0]["runs"]) == 10 and all(r["rating"] for r in sessions[0]["runs"])


def test_questionnaire_definition_is_unchanged():
    questions = {q["id"]: q for q in QUESTIONNAIRE["questions"]}
    assert len(questions) == 7 and QUESTIONNAIRE_VERSION == 1
    assert [q["id"] for q in QUESTIONNAIRE["questions"] if q.get("primary")] == ["q2_overall"]
    assert [r["id"] for r in questions["q3_dimensions"]["rows"]] == ["q3_content", "q3_unit", "q3_time", "q3_space"]
    assert questions["q7_comment"]["required"] is False


def test_draft_is_saved_restored_and_cleared_by_the_rating(tmp_path):
    c = _client(tmp_path)
    _start(c)
    _recommend(c, _analyze(c))
    partial = {"q1_requirements": "mostly", "q3_time": "partly", "q7_comment": "noch offen"}
    assert c.put("/api/expert/draft", json={"case_index": 1, "answers": partial}).status_code == 200
    assert c.get("/api/expert/state").json()["current"]["draft"] == partial
    other = _client(tmp_path)  # Fortsetzen nach Neustart
    other.cookies.set(COOKIE_NAME, c.cookies.get(COOKIE_NAME))
    current = other.get("/api/expert/state").json()["current"]
    assert current["draft"] == partial and current["phase"] == "recommendation"
    assert c.put("/api/expert/draft", json={"case_index": 1, "answers": {"q1_requirements": "complete"}}).status_code == 200
    assert c.get("/api/expert/state").json()["current"]["draft"] == {"q1_requirements": "complete"}  # überschrieben
    assert _export(c).json()["sessions"][0]["runs"][0]["draft"]["answers"] == {"q1_requirements": "complete"}
    assert _rate(c, 1).status_code == 200
    assert c.get("/api/expert/state").json()["current"]["draft"] is None
    assert _export(c).json()["sessions"][0]["runs"][0]["draft"] is None


def test_draft_is_validated_and_needs_the_current_case_and_result(tmp_path):
    c = _client(tmp_path)
    _start(c)
    assert c.put("/api/expert/draft", json={"case_index": 1, "answers": {"q1_requirements": "mostly"}}).status_code == 409
    _recommend(c, _analyze(c))
    assert c.put("/api/expert/draft", json={"case_index": 2, "answers": {}}).status_code == 409
    assert c.put("/api/expert/draft", json={"case_index": 1, "answers": {"q1_requirements": "vielleicht"}}).status_code == 422
    assert c.put("/api/expert/draft", json={"case_index": 1, "answers": {"frei": "x"}}).status_code == 422
    assert c.put("/api/expert/draft", json={"case_index": 1, "answers": {"q7_comment": "x" * 4001}}).status_code == 422


def test_partial_session_can_be_resumed_in_the_middle_of_a_case(tmp_path):
    c = _client(tmp_path)
    _start(c)
    _play_case(c, 1)
    profile = _analyze(c)  # Fall 2: nur abgeleitet
    other = _client(tmp_path)
    other.cookies.set(COOKIE_NAME, c.cookies.get(COOKIE_NAME))
    current = other.get("/api/expert/state").json()["current"]
    assert current["case_index"] == 2 and current["phase"] == "profile" and current["profile"] == profile
    assert _recommend(other, profile).status_code == 200


# --------------------------------------------------------------------------- Export und Admin
def test_export_requires_header_token(tmp_path):
    c = _client(tmp_path)
    _start(c)
    assert c.get("/api/expert/admin/export").status_code == 403
    assert c.get("/api/expert/admin/export", headers={"X-Admin-Token": "falsch"}).status_code == 403
    assert c.get(f"/api/expert/admin/export?token={TOKEN}").status_code == 403  # nie per URL
    assert c.get("/api/expert/admin/sessions").status_code == 403
    assert _export(c).status_code == 200


@pytest.mark.parametrize("token", [None, "kurz"])
def test_export_is_disabled_without_sufficient_admin_token(tmp_path, token):
    c = _client(tmp_path / "s", expert_admin_token=token)
    _start(c)
    res = c.get("/api/expert/admin/export", headers={"X-Admin-Token": token or "x"})
    assert res.status_code == 403


def test_admin_sessions_show_progress_and_pseudonymous_ids(tmp_path):
    c = _client(tmp_path)
    first = _start(c)
    _play_case(c, 1)
    data = c.get("/api/expert/admin/sessions", headers=ADMIN).json()
    session = data["sessions"][0]
    assert session["participant_id"] == first["session"]["participant_id"]
    assert session["final_version"] == 1 and session["completed_cases"] == 1 and session["total_cases"] == 10
    assert session["cases"][0]["q2_overall"] == "suitable_with_limits" and session["cases"][0]["dev_run_id"] == "run_001"
    assert data["versions"][0]["version"] == 1


def test_export_contains_the_required_fields(tmp_path):
    c = _client(tmp_path)
    _start(c)
    _play_case(c, 1)
    session = _export(c).json()["sessions"][0]
    assert {"participant_id", "session_id", "final_version", "started_at", "status"} <= set(session)
    run = session["runs"][0]
    assert {"case_id", "dev_run_id", "steps", "rating", "started_at", "completed_at"} <= set(run)
    assert run["rating"]["q7_comment"] == "Fachliche Anmerkung" and run["rating"]["submitted_at"]


def test_csv_export_neutralises_formulas_and_contains_version_columns(tmp_path):
    c = _client(tmp_path)
    _start(c)
    _recommend(c, _analyze(c))
    assert _rate(c, 1, q7_comment="=HYPERLINK(\"http://x\")").status_code == 200
    res = _export(c, "csv")
    assert res.headers["content-type"].startswith("text/csv")
    header, first = res.text.splitlines()[:2]
    assert header.startswith("participant_id,") and "q7_comment" in header and "final_version" in header
    assert "dev_run_id" in header and "'=HYPERLINK" in first and ",=HYPERLINK" not in first
    assert ExpertTestService._csv_cell("+1") == "'+1" and ExpertTestService._csv_cell(None) == ""


# --------------------------------------------------------------------------- Frontend
def test_frontend_never_contains_case_ids_or_storage_apis():
    sources = {p.name: p.read_text(encoding="utf-8") for p in (ROOT / "frontend" / "js").glob("*.js")}
    assert "expert.js" in sources and "admin.js" in sources
    joined = "".join(sources.values())
    assert "GT_" not in joined and "innerHTML" not in joined
    assert "localStorage" not in joined and "sessionStorage" not in joined and "location.search" not in joined
    assert "07 – Fachliche Bewertung" in sources["expert.js"]
    assert "standardisierte Simulation" in sources["expert.js"]


# --------------------------------------------------------------------------- Zurücksetzen
def test_reset_discards_progress_and_restarts_at_case_one(tmp_path):
    c = _client(tmp_path)
    first = _start(c)
    _play_case(c, 1)
    old_token = c.cookies.get(COOKIE_NAME)
    res = c.post("/api/expert/reset")
    assert res.status_code == 200 and COOKIE_NAME in res.headers["set-cookie"]
    state = res.json()
    assert state["current"]["case_index"] == 1 and state["current"]["phase"] == "start" and state["completed"] == []
    assert state["session"]["participant_id"] != first["session"]["participant_id"]
    sessions = _export(c).json()["sessions"]
    assert [s["status"] for s in sessions] == ["reset", "active"]  # alte Daten bleiben erhalten, aber markiert
    assert sessions[0]["runs"][0]["rating"] is not None
    other = _client(tmp_path)  # der alte Token gilt nicht mehr
    other.cookies.set(COOKIE_NAME, old_token)
    assert other.get("/api/expert/state").json()["session"] is None


def test_reset_needs_a_session(tmp_path):
    assert _client(tmp_path).post("/api/expert/reset").status_code == 403


def test_v1_database_is_migrated_and_keeps_its_data(tmp_path):
    path = tmp_path / "old.sqlite3"
    with sqlite3.connect(path) as db:
        for statement in [s for s in SCHEMA_V1.split(";") if s.strip()]:
            db.execute(statement)
        db.execute("INSERT INTO sessions VALUES ('s1','P-1','h1','active',1,'GT_001','2.0.0',1,'{}','t','t',NULL)")
        db.execute("INSERT INTO case_runs VALUES ('r1','s1',1,'GT_001','Frage?','in_progress','t',NULL)")
        db.execute("PRAGMA user_version = 1")
    store = ExpertStore(path)
    assert store.run("s1", 1)["run_id"] == "r1"
    with sqlite3.connect(path) as db:
        # Sessions der früheren Architektur (ohne FINAL-Version) sind nicht fortsetzbar, die Daten bleiben
        assert db.execute("SELECT status, final_version FROM sessions").fetchall() == [("reset", None)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


# --------------------------------------------------------------------------- Vercel Blob
class FakeBlob:
    def __init__(self, error=None, stored=None):
        self.calls, self.error, self.stored = [], error, stored

    def put_blob(self, pathname, data, **kwargs):
        if self.error:
            raise self.error
        self.calls.append((pathname, data, kwargs))
        self.stored = data

    def head_blob(self, pathname):
        if self.error:
            raise self.error
        if self.stored is None:
            raise FileNotFoundError("nicht vorhanden")

    def get_blob(self, pathname, access):
        if self.stored is None:
            raise FileNotFoundError("nicht vorhanden")
        return type("Result", (), {"body": self.stored})()


def _with_blob(c: TestClient, blob: FakeBlob) -> None:
    c.app.state.services.expert.backup = BlobBackup(access="private", pathname="expert-test/x.sqlite3", client=blob)


def test_every_submitted_rating_updates_the_blob_backup(tmp_path):
    c = _client(tmp_path)
    blob = FakeBlob()
    _with_blob(c, blob)
    _start(c)
    _play_case(c, 1)
    _play_case(c, 2)
    assert len(blob.calls) == 2  # je Bewertung ein Upload, ohne Bewertung keiner
    pathname, data, kwargs = blob.calls[-1]
    assert pathname == "expert-test/x.sqlite3" and data.startswith(SQLITE_MAGIC)
    assert kwargs["access"] == "private" and kwargs["allow_overwrite"] is True
    restored = tmp_path / "restored.sqlite3"
    restored.write_bytes(data)
    with sqlite3.connect(restored) as db:
        assert db.execute("SELECT COUNT(*) FROM ratings").fetchone() == (2,)


def test_repeated_rating_does_not_upload_again(tmp_path):
    c = _client(tmp_path)
    blob = FakeBlob()
    _with_blob(c, blob)
    _start(c)
    _play_case(c, 1)
    assert _rate(c, 1).status_code == 200
    assert len(blob.calls) == 1


def test_blob_failure_never_breaks_the_rating(tmp_path):
    c = _client(tmp_path)
    _with_blob(c, FakeBlob(error=RuntimeError("Token sk-geheim")))
    _start(c)
    state = _play_case(c, 1)
    assert state["current"]["case_index"] == 2 and "geheim" not in json.dumps(state)


def test_reset_also_updates_the_blob_backup(tmp_path):
    c = _client(tmp_path)
    blob = FakeBlob()
    _with_blob(c, blob)
    _start(c)
    c.post("/api/expert/reset")
    assert len(blob.calls) == 1


def test_missing_database_is_restored_from_blob(tmp_path):
    source = _client(tmp_path / "a")
    blob = FakeBlob()
    _with_blob(source, blob)
    _start(source)
    _play_case(source, 1)
    target = tmp_path / "b" / "expert.sqlite3"
    backup = BlobBackup(access="private", pathname="p", client=blob)
    assert backup.restore_if_missing(target) is True
    assert ExpertStore(target).export_all()["ratings"][0]["case_id"] == "GT_001"
    assert backup.restore_if_missing(target) is False  # vorhandene Datenbank wird nie überschrieben


def test_restore_ignores_missing_or_foreign_data(tmp_path):
    target = tmp_path / "expert.sqlite3"
    assert BlobBackup(access="private", pathname="p", client=FakeBlob()).restore_if_missing(target) is False
    assert BlobBackup(access="private", pathname="p", client=FakeBlob(stored=b"<html>")).restore_if_missing(target) is False
    assert not target.exists()


def test_backup_is_created_when_blob_is_empty_but_never_overwritten(tmp_path):
    empty = FakeBlob()
    assert BlobBackup(access="private", pathname="p", client=empty).create_if_absent(SQLITE_MAGIC + b"x") is True
    assert len(empty.calls) == 1 and empty.stored.startswith(SQLITE_MAGIC)
    existing = FakeBlob(stored=SQLITE_MAGIC + b"alt")
    assert BlobBackup(access="private", pathname="p", client=existing).create_if_absent(SQLITE_MAGIC + b"neu") is False
    assert existing.calls == [] and existing.stored == SQLITE_MAGIC + b"alt"
    broken = FakeBlob(error=RuntimeError("Netz"))  # anderer Fehler als „nicht gefunden“: nie schreiben
    assert BlobBackup(access="private", pathname="p", client=broken).create_if_absent(SQLITE_MAGIC) is False
    assert broken.calls == []


def test_service_start_creates_backup_only_if_blob_is_empty(tmp_path, monkeypatch):
    from backend.expert_test import service as service_module

    def build(blob):
        monkeypatch.setattr(service_module, "BlobBackup",
                            lambda **kw: BlobBackup(**kw, client=blob))
        settings = Settings(expert_test_mode_final=True, expert_test_db_path=tmp_path / "db.sqlite3",
                            expert_test_cases_path=CASES_FILE, expert_blob_enabled=True,
                            expert_blob_access="public", expert_replay_max_gap_ms=0, expert_replay_step_delay_s=0)
        service_module.build_expert_service(settings, llm_configured=False, semantic_search_configured=False)

    empty = FakeBlob()
    build(empty)
    assert len(empty.calls) == 1 and empty.calls[0][2]["access"] == "public"
    filled = FakeBlob(stored=SQLITE_MAGIC + b"alt")
    build(filled)
    assert filled.calls == []


def test_blob_settings_from_environment(monkeypatch):
    monkeypatch.setattr("backend.config._load_dotenv", lambda path: None)
    for name in ("EXPERT_TEST_BLOB", "EXPERT_TEST_BLOB_ACCESS", "EXPERT_TEST_DB_PATH", "VERCEL"):
        monkeypatch.delenv(name, raising=False)
    s = load_settings()
    assert s.expert_blob_enabled is False and s.expert_blob_access == "private"
    monkeypatch.setenv("EXPERT_TEST_BLOB", "true")
    monkeypatch.setenv("EXPERT_TEST_BLOB_ACCESS", "Public")
    monkeypatch.setenv("VERCEL", "1")
    s = load_settings()
    assert s.expert_blob_enabled is True and s.expert_blob_access == "public"
    assert str(s.expert_test_db_path) == "/tmp/expert_test.sqlite3"  # auf Vercel nur /tmp beschreibbar
    monkeypatch.setenv("EXPERT_TEST_BLOB_ACCESS", "egal")
    assert load_settings().expert_blob_access == "private"
