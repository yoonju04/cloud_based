"""Open-loop and closed-loop replay of a capsule.

Open loop feeds the consumed planning rows, in order, through `planning.plan`.
Closed loop re-simulates the local plant and, at each planning step, reads the
live state at the source time stored in `execution_timeline.json`.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from adapters.scenario import ScenarioParams
from autonomy.interfaces import ObjectState, PlanningInput
from autonomy.planning import PlannerState, plan
from adapters.esmini_adapter import default_backend
from runtime.simulation import run_logical


def load_planning_rows(capsule_dir: Path) -> list[dict]:
    frame = pd.read_parquet(Path(capsule_dir) / "planning_inputs.parquet")
    return frame.to_dict(orient="records")


def load_timeline(capsule_dir: Path) -> list[dict]:
    payload = json.loads((Path(capsule_dir) / "execution_timeline.json").read_text(encoding="utf-8"))
    return payload["steps"]


def load_initial_state(capsule_dir: Path) -> dict:
    return json.loads((Path(capsule_dir) / "initial_state.json").read_text(encoding="utf-8"))


def replay_open_loop(rows: list[dict]) -> dict:
    memory = PlannerState()
    compared = 0
    bool_mismatches = 0
    max_abs = 0.0
    brake_onset = None
    recomputed_brake = None
    for row in rows:
        planning_input = PlanningInput(
            timestamp=float(row["simulation_time"]),
            ego_velocity=float(row["ego_velocity"]),
            object_state=ObjectState(
                timestamp=float(row["object_timestamp"]),
                sequence_id=int(row["sequence_id"]),
                distance=float(row["distance"]),
                relative_velocity=float(row["relative_velocity"]),
            ),
        )
        output, memory = plan(planning_input, memory)
        compared += 1
        recorded_flag = bool(row["emergency_braking"])
        if output.emergency_braking != recorded_flag:
            bool_mismatches += 1
        max_abs = max(max_abs, abs(output.target_acceleration - float(row["target_acceleration"])))
        if recorded_flag and brake_onset is None:
            brake_onset = float(row["simulation_time"])
        if output.emergency_braking and recomputed_brake is None:
            recomputed_brake = float(row["simulation_time"])
    match = compared > 0 and bool_mismatches == 0 and max_abs <= 1e-9
    return {
        "match": match,
        "match_ratio": 1.0 if match else (compared - bool_mismatches) / compared if compared else 0.0,
        "steps": compared,
        "bool_mismatches": bool_mismatches,
        "max_abs_accel_error": max_abs,
        "recorded_brake_onset_s": brake_onset,
        "recomputed_brake_onset_s": recomputed_brake,
        "brake_onset_match": brake_onset == recomputed_brake,
    }


def replay_closed_loop(capsule_dir: Path):
    initial = load_initial_state(capsule_dir)
    params = ScenarioParams.from_dict(initial["params"])
    timeline = load_timeline(capsule_dir)
    duration_ms = 8500
    if timeline:
        duration_ms = max(duration_ms, int(timeline[-1]["simulation_time_ms"]) + 50)
    return run_logical(
        params,
        delay_ms=0,
        timeline=timeline,
        duration_ms=duration_ms,
        name="capsule-replay",
        mode="closed-loop-replay",
        simulator="local-capsule-replay",
        seed=int(initial.get("seed", 147)),
        backend=default_backend(),
    )


def counterfactual_latest(capsule_dir: Path):
    """Same plant and planner, with the latest ObjectState on every planning step."""
    initial = load_initial_state(capsule_dir)
    params = ScenarioParams.from_dict(initial["params"])
    return run_logical(
        params,
        delay_ms=0,
        timeline=None,
        duration_ms=8500,
        name="counterfactual-latest",
        mode="counterfactual-no-staleness",
        simulator="local-counterfactual",
        seed=int(initial.get("seed", 147)),
        backend=default_backend(),
    )
