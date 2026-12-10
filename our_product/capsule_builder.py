"""Build the Investigation Capsule from a cloud run and the evidence agent's report.

Layout follows the 12-05 note. Tables are JSON for now (no parquet engine in
the demo environment); the evidence plots are drawn by the web view from
evidence/timing.json instead of PNGs.

    capsule_<RUN>/
      manifest.json  planning_inputs.json  perception_trace.json
      execution_timeline.json  initial_state.json  failure_assertion.json
      replay_test.py  evidence/timing.json  investigation_report.json

Only the context window the evidence agent selected goes in. Outside it the
replay uses the stack's nominal timing.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from adapters.replay_adapter import timeline_from_telemetry
from our_product.evidence_agent import EvidenceReport
from sim_stack import aeb
from sim_stack.esmini_aeb import LANE_CHANGE_S

REPO = Path(__file__).resolve().parents[1]

REPLAY_TEST = '''"""Capsule replay test: the cloud failure must come back on a local simulator.

    pytest replay_test.py            (esmini if ESMINI_HOME is set, else the kinematic stand-in)
"""
import json
import os
from pathlib import Path

from evaluation.scenario_runner import run

HERE = Path(__file__).parent


def test_cloud_failure_reproduces_with_capsule_context():
    timeline = json.loads((HERE / "execution_timeline.json").read_text(encoding="utf-8"))
    expected = json.loads((HERE / "failure_assertion.json").read_text(encoding="utf-8"))
    simulator = "esmini" if os.getenv("ESMINI_HOME") else "kinematic"
    result = run(simulator=simulator, timeline=timeline)["assertion"]
    assert result["verdict"] == "FAIL"
    assert abs(result["failure_time_s"] - expected["failure_time_s"]) <= 0.1
'''


def _commit() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=str(REPO), capture_output=True, text=True,
                              timeout=10).stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def build(run: dict, report: EvidenceReport, *, run_id: str, environment: dict) -> dict[str, object]:
    """Return {relative path: content}. JSON values are dicts/lists; replay_test.py is text."""
    t0, t1 = report.window["t_start"], report.window["t_end"]
    perception = [r for r in run["perception"] if t0 <= r["scheduled_time"] <= t1]
    planning = [r for r in run["planning"] if t0 <= r["scheduled_time"] <= t1]
    timeline = timeline_from_telemetry(perception, planning)
    timeline["window"] = report.window
    first_truth = run["truth"][0]
    files: dict[str, object] = {
        "manifest.json": {
            "capsule_format": "fts-capsule/0.1",
            "run_id": run_id,
            "scenario_id": aeb.SCENARIO_ID,
            "requirement_id": aeb.REQUIREMENT_ID,
            "stack": {"repo": "cloud_based", "commit": _commit(), "modules": ["perception", "planning", "control"]},
            "source_environment": environment,
            "simulator_clock": {"step_s": 0.01, "perception_period_s": 0.05, "planning_period_s": 0.05, "planning_offset_s": 0.02},
            "context_window": report.window,
            "files": ["planning_inputs.json", "perception_trace.json", "execution_timeline.json", "initial_state.json",
                      "failure_assertion.json", "replay_test.py", "evidence/timing.json", "investigation_report.json"],
            "note": "클라우드 전체 실행 환경이 아니라 실패에 영향을 준 실행 맥락만 담았다.",
        },
        "initial_state.json": {
            "ego": {"s": first_truth["ego_s"], "v": first_truth["ego_v"], "lane": -3},
            "lead": {"s": first_truth["lead_s"], "v": first_truth["lead_v"], "lane": -2},
            "scenario": {"cut_in_distance_m": aeb.CUT_IN_DISTANCE_M, "cut_in_done_s": aeb.TRIGGER_S,
                         "lane_change_s": LANE_CHANGE_S, "lead_decel_mps2": aeb.LEAD_DECEL, "road": "esmini e6mini road 0"},
            "seed": run["meta"].get("seed"),
        },
        "planning_inputs.json": [
            {"message_id": r["message_id"], "scheduled_time": r["scheduled_time"], "execution_start": r["execution_start"],
             "execution_end": r["execution_end"], "consumed_message_id": r["consumed_message_id"],
             "latest_available_id": r["state_snapshot"]["latest_available_id"], "data_age_ms": r["state_snapshot"]["data_age_ms"],
             "input_payload": r["input_payload"], "output_payload": r["output_payload"]}
            for r in planning
        ],
        "perception_trace.json": [
            {"message_id": r["message_id"], "scheduled_time": r["scheduled_time"], "execution_start": r["execution_start"],
             "execution_end": r["execution_end"], "publish_time": r["publish_time"], "receive_time": r["receive_time"],
             "output_payload": r["output_payload"]}
            for r in perception
        ],
        "execution_timeline.json": timeline,
        "failure_assertion.json": run["assertion"],
        "investigation_report.json": {k: v for k, v in report.to_dict().items() if k != "failure"},
        "evidence/timing.json": {"stale": report.stale, "deadline_misses": report.deadline_misses,
                                 "perception": report.perception, "braking": report.braking},
        "replay_test.py": REPLAY_TEST,
    }
    return files


def write(folder: Path, files: dict[str, object]) -> Path:
    folder = Path(folder)
    for rel, content in files.items():
        path = folder / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False, indent=1)
        path.write_text(text, encoding="utf-8")
    return folder
