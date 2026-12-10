"""Counterfactual: remove only the stale consume schedule.

The local plant and `planning.py` stay as they are. One replay injects the
capsule timeline (the failure). The other feeds the latest ObjectState every
step. Collision is read off the trajectories this module just produced.
`root_cause` is left null; the report records which candidate the experiments
support.
"""

from __future__ import annotations

import json
from pathlib import Path

from our_product.evidence_agent import plot_braking_comparison
from our_product.replay_engine import counterfactual_latest, replay_closed_loop, replay_open_loop, load_planning_rows


def verify_capsule(capsule_dir: Path, nominal_trajectory: list[dict] | None = None) -> dict:
    capsule_dir = Path(capsule_dir)
    rows = load_planning_rows(capsule_dir)
    open_loop = replay_open_loop(rows)
    closed = replay_closed_loop(capsule_dir)
    fresh = counterfactual_latest(capsule_dir)
    closed_collision = closed.collision_time_s is not None or closed.min_gap_m <= 0.0
    fresh_collision = fresh.collision_time_s is not None or fresh.min_gap_m <= 0.0
    fresh_pass = (not fresh_collision) and fresh.min_gap_m > 0.5
    cause_isolated = open_loop["match"] and closed_collision and fresh_pass
    result = {
        "open_loop": open_loop,
        "closed_loop_replay": {
            "collision": closed_collision,
            "collision_time_s": closed.collision_time_s,
            "min_gap_m": closed.min_gap_m,
            "min_ttc_s": None if _infinite(closed.min_ttc_s) else closed.min_ttc_s,
            "brake_onset_s": closed.brake_onset_s,
            "verdict": "FAIL" if closed_collision else "PASS",
        },
        "counterfactual": {
            "description": "same local plant and planning.py, staleness removed, latest ObjectState every step",
            "collision": fresh_collision,
            "collision_time_s": fresh.collision_time_s,
            "min_gap_m": fresh.min_gap_m,
            "min_ttc_s": None if _infinite(fresh.min_ttc_s) else fresh.min_ttc_s,
            "brake_onset_s": fresh.brake_onset_s,
            "verdict": "PASS" if fresh_pass else "FAIL",
        },
        "cause_isolated": cause_isolated,
        "statement": (
            "not a Planning logic bug, but stale input consumption due to Perception overrun"
            if cause_isolated
            else "counterfactual did not isolate staleness"
        ),
    }

    report_path = capsule_dir / "investigation_report.json"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    report["open_loop"] = open_loop
    report["closed_loop_replay"] = result["closed_loop_replay"]
    report["counterfactual"] = result["counterfactual"]
    report["root_cause"] = None
    if cause_isolated:
        report["conclusion"] = result["statement"]
        for candidate in report.get("ranked_cause_candidates", []):
            if candidate.get("module") == "perception" and candidate.get("status") == "supported":
                candidate["counterfactual"] = "removing staleness yields a clear stop; injecting the recorded schedule collides"
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    series = []
    if nominal_trajectory:
        series.append(("local nominal", nominal_trajectory, "#15803d"))
    # The SIL trajectory is not stored on the capsule. The closed-loop replay is
    # the local reproduction; callers pass the original SIL trajectory when they have it.
    series.append(("capsule local replay", closed.trajectory, "#c2410c"))
    series.append(("counterfactual latest input", fresh.trajectory, "#1d4ed8"))
    plot_braking_comparison(series, capsule_dir / "evidence" / "braking_comparison.png")
    result["trajectories"] = {
        "closed": closed.trajectory,
        "counterfactual": fresh.trajectory,
    }
    return result


def verify_with_reference(capsule_dir: Path, nominal_trajectory: list[dict], sil_trajectory: list[dict]) -> dict:
    """Write the three-curve comparison the demo shows: nominal, SIL, capsule replay."""
    result = verify_capsule(capsule_dir, nominal_trajectory=None)
    plot_braking_comparison(
        [
            ("local nominal", nominal_trajectory, "#15803d"),
            ("cloud SIL failure", sil_trajectory, "#b91c1c"),
            ("capsule local replay", result["trajectories"]["closed"], "#c2410c"),
        ],
        Path(capsule_dir) / "evidence" / "braking_comparison.png",
    )
    return result


def _infinite(value: float) -> bool:
    try:
        return value == float("inf") or value != value
    except TypeError:
        return True
