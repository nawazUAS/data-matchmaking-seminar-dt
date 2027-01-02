"""Wiedergabe einer freigegebenen Aufzeichnung (FINAL): zeitlicher Ablauf der Vorschau-Ereignisse.

Nichts wird neu berechnet. Die aufgezeichneten Vorschau-Ereignisse des Ableitungsschritts werden mit ihren
ursprünglichen Abständen (gedeckelt durch `expert_replay_max_gap_ms`) wieder ausgegeben, damit alle Experten
denselben Ablauf sehen, ohne dass lange Modellwartezeiten mit abgespielt werden.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from .recording import step_of
from .workflow import STEP_REQUIREMENTS


def preview_timeline(doc: dict[str, Any], max_gap_ms: int) -> Iterator[tuple[float, dict[str, Any]]]:
    """`(Wartezeit in Sekunden, Vorschau)` je aufgezeichnetem Vorschau-Ereignis."""
    previous = 0
    for event in step_of(doc, STEP_REQUIREMENTS)["events"]:
        if event["type"] != "preview":
            continue
        gap = max(0, min(int(event["t_ms"]) - previous, max_gap_ms))
        previous = int(event["t_ms"])
        yield gap / 1000.0, event["data"]
