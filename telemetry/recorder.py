"""Common telemetry recorder, the same on every simulator."""

from __future__ import annotations

from dataclasses import asdict

from telemetry.trace_schema import TraceRecord


class TelemetryRecorder:
    def __init__(self) -> None:
        self.records: list[TraceRecord] = []
        self.truth: list[dict] = []

    def record(self, rec: TraceRecord) -> None:
        self.records.append(rec)

    def world(self, row: dict) -> None:
        self.truth.append(row)

    def rows(self, module: str | None = None) -> list[dict]:
        return [asdict(r) for r in self.records if module is None or r.module == module]
