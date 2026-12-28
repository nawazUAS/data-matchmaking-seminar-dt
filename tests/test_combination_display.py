"""Anzeige-Hilfe der Kombinationskarte: Zeitraum je Datensatz."""

from __future__ import annotations

from backend.core.catalog import TimeSpan
from backend.services.metadata_checks import span_label


def _span(start: int, end: int | None) -> TimeSpan:
    return TimeSpan(start_year=start, end_year=end, start_detail="", end_detail="")


def test_span_label_open_end_only_with_assumption():
    assert span_label(_span(1999, None), True) == "1999–offen"
    assert span_label(_span(1999, None), False) == "ab 1999 (Ende nicht dokumentiert)"
    assert span_label(_span(2001, 2010), False) == "2001–2010"
