"""Write the raw execution log as JSONL and Parquet."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pandas as pd

from runtime.results import RunBundle
from telemetry.trace_schema import TRACE_FIELDS


class ExecutionRecorder:
    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.jsonl_path = self.directory / "execution_log.jsonl"
        self.parquet_path = self.directory / "execution_log.parquet"
        self.records: list[dict] = []
        self._handle = self.jsonl_path.open("w", encoding="utf-8")

    def write(self, record: dict) -> None:
        self.records.append(record)
        self._handle.write(json.dumps(record, separators=(",", ":")) + "\n")

    def extend(self, records: list[dict]) -> None:
        for record in records:
            self.write(record)

    def close(self) -> Path:
        self._handle.close()
        frame = _frame(self.records)
        frame.to_parquet(self.parquet_path, index=False)
        return self.parquet_path


def write_records(directory: Path, records: list[dict]) -> None:
    recorder = ExecutionRecorder(directory)
    recorder.extend(records)
    recorder.close()


def read_jsonl(path: Path) -> list[dict]:
    rows = []
    with Path(path).open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def save_bundle(directory: Path, bundle: RunBundle) -> Path:
    directory = Path(directory)
    write_records(directory, bundle.records)
    summary = {
        "name": bundle.name,
        "simulator": bundle.simulator,
        "mode": bundle.mode,
        "seed": bundle.seed,
        "timeline": bundle.timeline,
        "planning_rows": bundle.planning_rows,
        "perception_rows": bundle.perception_rows,
        "initial_state": bundle.initial_state,
        "params": bundle.params,
        "runtime_config": bundle.runtime_config,
        "min_gap_m": bundle.min_gap_m,
        "min_ttc_s": bundle.min_ttc_s,
        "min_gap_time_s": bundle.min_gap_time_s,
        "collision_time_s": bundle.collision_time_s,
        "brake_onset_s": bundle.brake_onset_s,
        "max_data_age_ms": bundle.max_data_age_ms,
        "perception_duration_s": bundle.perception_duration_s,
        "workload_pids": bundle.workload_pids,
        "perception_pid": bundle.perception_pid,
        "trajectory": bundle.trajectory,
    }
    path = directory / "run_summary.json"
    path.write_text(json.dumps(_json_safe(summary), indent=2) + "\n", encoding="utf-8")
    return directory


def load_bundle(directory: Path) -> RunBundle:
    directory = Path(directory)
    summary = json.loads((directory / "run_summary.json").read_text(encoding="utf-8"))
    records = read_jsonl(directory / "execution_log.jsonl")
    bundle = RunBundle(
        name=summary["name"],
        simulator=summary["simulator"],
        mode=summary["mode"],
        seed=int(summary["seed"]),
        records=records,
        trajectory=summary.get("trajectory") or [],
        timeline=summary.get("timeline") or [],
        planning_rows=summary.get("planning_rows") or [],
        perception_rows=summary.get("perception_rows") or [],
        initial_state=summary.get("initial_state") or {},
        params=summary.get("params") or {},
        runtime_config=summary.get("runtime_config") or {},
        perception_duration_s=summary.get("perception_duration_s") or [],
        workload_pids=summary.get("workload_pids") or [],
        perception_pid=summary.get("perception_pid"),
    )
    bundle.min_gap_m = summary.get("min_gap_m") if summary.get("min_gap_m") is not None else math.inf
    bundle.min_ttc_s = summary.get("min_ttc_s") if summary.get("min_ttc_s") is not None else math.inf
    bundle.min_gap_time_s = summary.get("min_gap_time_s")
    bundle.collision_time_s = summary.get("collision_time_s")
    bundle.brake_onset_s = summary.get("brake_onset_s")
    bundle.max_data_age_ms = summary.get("max_data_age_ms") or 0.0
    return bundle


def _json_safe(value):
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _frame(records: list[dict]) -> pd.DataFrame:
    rows = []
    for record in records:
        row = {key: record.get(key) for key in TRACE_FIELDS}
        for key in ("input_payload", "output_payload", "state_snapshot"):
            value = row.get(key)
            if not isinstance(value, str):
                row[key] = json.dumps(value if value is not None else {})
        rows.append(row)
    return pd.DataFrame(rows)
