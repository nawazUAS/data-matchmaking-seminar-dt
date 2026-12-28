"""Neuester Data Report: Auswahl des ersten PDF-Links, Host-Prüfung, Cache und Weiterleitung (ohne Netzwerk)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.config import Settings
from backend.container import build_services
from backend.main import create_app
from backend.services.data_reports import DataReportResolver, latest_report_url
from tests.conftest import ROOT

PAGE = "https://www.bundesbank.de/en/bundesbank/research/rdsc/research-data/vjkre-618014"
HTML = (
    '<a href="/resource/blob/1/a/B/other.pdf">Sonstiges</a>'
    '<a title="Data Reports">Data Reports</a>'
    '<a href="/resource/blob/2/b/B/2026-01-vjkre-data.pdf">neu</a>'
    '<a href="/resource/blob/3/c/B/2024-16-vjkre-data.pdf">alt</a>'
)


def test_latest_report_is_first_pdf_after_data_reports_heading():
    assert latest_report_url(HTML, PAGE) == "https://www.bundesbank.de/resource/blob/2/b/B/2026-01-vjkre-data.pdf"


def test_latest_report_none_without_section_or_for_foreign_host():
    assert latest_report_url("<p>nichts</p>", PAGE) is None
    foreign = '<a title="Data reports"></a><a href="https://evil.example/x.pdf">x</a>'
    assert latest_report_url(foreign, PAGE) is None


def test_resolver_falls_back_to_page_and_caches():
    calls: list[str] = []

    def failing(url: str) -> str:
        calls.append(url)
        raise OSError("offline")

    r = DataReportResolver(fetch=failing)
    assert r.resolve(PAGE) == PAGE
    assert r.resolve(PAGE) == PAGE
    assert len(calls) == 1


def test_resolver_never_fetches_other_hosts():
    def fetch(_: str) -> str:
        raise AssertionError("darf nicht abgerufen werden")

    other = "https://favis.inet.bundesbank.de/otcs/cs.exe/app/nodes/443253988"
    assert DataReportResolver(fetch=fetch).resolve(other) == other


def _client(fetch) -> TestClient:
    services = build_services(Settings(openai_api_key=None, cache_dir=ROOT / ".cache" / "test-reports"), use_openai=False)
    services.reports = DataReportResolver(fetch=fetch)
    return TestClient(create_app(services=services), follow_redirects=False)


def test_endpoint_redirects_to_latest_report():
    r = _client(lambda _: HTML).get("/api/data-report/VJKRE")
    assert r.status_code == 302
    assert r.headers["location"].endswith("2026-01-vjkre-data.pdf")


def test_endpoint_unknown_dataset_is_404_without_details():
    r = _client(lambda _: HTML).get("/api/data-report/GIBT-ES-NICHT")
    assert r.status_code == 404
