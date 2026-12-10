"""Build `artifacts/capsule_RUN_<id>/` from a raw execution bundle."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from our_product.evidence_agent import (
    build_evidence,
    conclusion_from,
    plot_timing,
    ranked_causes,
)
from sil_platform import __version__

PLATFORM_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = PLATFORM_ROOT.parent


def build_capsule(bundle, output_root: Path, run_id: str = "147") -> Path:
    evidence = build_evidence(bundle.records)
    analysis = evidence["analysis"]
    candidates = ranked_causes(analysis)
    capsule_dir = Path(output_root) / f"capsule_RUN_{run_id}"
    evidence_dir = capsule_dir / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)

    manifest = {
        "capsule_id": f"capsule_RUN_{run_id}",
        "run_id": str(run_id),
        "revision": evidence["revision"],
        "sw_version": __version__,
        "git_commit": _git_commit(),
        "simulator": bundle.simulator,
        "seed": bundle.seed,
        "scenario": "aeb_deceleration",
        "runtime_config": bundle.runtime_config,
        "mode": bundle.mode,
        "window_s": evidence["window_s"],
        "a2a_expanded": evidence["revision"] >= 2,
        "created_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    _write_json(capsule_dir / "manifest.json", manifest)
    _write_json(
        capsule_dir / "initial_state.json",
        {
            **bundle.initial_state,
            "seed": bundle.seed,
            "simulator": bundle.simulator,
        },
    )
    _write_json(
        capsule_dir / "execution_timeline.json",
        {
            "dt_ms": 25,
            "planning_period_ms": 50,
            "steps": bundle.timeline,
        },
    )
    _write_json(
        capsule_dir / "failure_assertion.json",
        {
            "observed": {
                "collision": analysis["collision_time_s"] is not None,
                "collision_time_s": analysis["collision_time_s"],
                "min_gap_m": analysis["min_gap_m"],
                "min_gap_time_s": analysis["min_gap_time_s"],
                "min_ttc_s": analysis["min_ttc_s"],
                "brake_onset_s": analysis["brake_onset_s"],
                "max_data_age_ms": analysis["max_data_age_ms"],
            },
            "root_cause": None,
            "note": "Observed from the raw execution log. root_cause stays null until a person confirms it.",
        },
    )
    pd.DataFrame(bundle.planning_rows).to_parquet(capsule_dir / "planning_inputs.parquet", index=False)
    pd.DataFrame(bundle.perception_rows).to_parquet(capsule_dir / "perception_trace.parquet", index=False)
    plot_timing(bundle.records, analysis, evidence_dir / "timing_plot.png", evidence["window_s"])
    (capsule_dir / "replay_test.py").write_text(_replay_test_source(run_id), encoding="utf-8")

    report = {
        "capsule_id": manifest["capsule_id"],
        "revision": evidence["revision"],
        "root_cause": None,
        "t_fail_s": analysis["t_fail_s"],
        "conclusion": conclusion_from(candidates, analysis),
        "ranked_cause_candidates": candidates,
        "excluded_modules": [item["module"] for item in candidates if item["status"] == "rejected"],
        "a2a_history": evidence["history"],
        "signals": {
            "max_data_age_ms": analysis["max_data_age_ms"],
            "perception_overrun_count": analysis["perception_overrun_count"],
            "perception_deadline_misses": analysis["perception_deadline_misses"],
            "rising_data_age": analysis["rising_data_age"],
            "stale_at_brake": analysis["stale_at_brake"],
            "planning_consistency": analysis["planning_consistency"],
            "control_median_abs_error_mps2": analysis["control_median_abs_error_mps2"],
            "brake_onset_s": analysis["brake_onset_s"],
            "collision_time_s": analysis["collision_time_s"],
            "min_gap_m": analysis["min_gap_m"],
        },
        "counterfactual": None,
        "open_loop": None,
        "closed_loop_replay": None,
    }
    _write_json(capsule_dir / "investigation_report.json", report)
    return capsule_dir


def _replay_test_source(run_id: str) -> str:
    return f'''"""Open-loop reproduction for capsule_RUN_{run_id}.

Run from anywhere:
    python replay_test.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

CAPSULE_DIR = Path(__file__).resolve().parent
PLATFORM_ROOT = CAPSULE_DIR.parents[1]
if not (PLATFORM_ROOT / "autonomy" / "planning.py").is_file():
    PLATFORM_ROOT = Path(r"{PLATFORM_ROOT}")
sys.path.insert(0, str(PLATFORM_ROOT))

from autonomy.interfaces import ObjectState, PlanningInput
from autonomy.planning import PlannerState, plan


def main() -> None:
    frame = pd.read_parquet(CAPSULE_DIR / "planning_inputs.parquet")
    rows = frame.to_dict(orient="records")
    memory = PlannerState()
    mismatches = 0
    max_abs = 0.0
    brake_row = None
    for row in rows:
        incoming = PlanningInput(
            timestamp=float(row["simulation_time"]),
            ego_velocity=float(row["ego_velocity"]),
            object_state=ObjectState(
                timestamp=float(row["object_timestamp"]),
                sequence_id=int(row["sequence_id"]),
                distance=float(row["distance"]),
                relative_velocity=float(row["relative_velocity"]),
            ),
        )
        output, memory = plan(incoming, memory)
        if output.emergency_braking != bool(row["emergency_braking"]):
            mismatches += 1
        max_abs = max(max_abs, abs(output.target_acceleration - float(row["target_acceleration"])))
        if brake_row is None and bool(row["emergency_braking"]):
            brake_row = row
    if mismatches or max_abs > 1e-9:
        raise SystemExit(f"open-loop mismatch: flags={{mismatches}} max_abs={{max_abs}}")
    if brake_row is None:
        raise SystemExit("open-loop did not observe emergency braking in the recorded inputs")
    age = float(brake_row["data_age_ms"])
    if age < 150:
        raise SystemExit(f"brake onset was not fed a stale object state (data_age_ms={{age}})")
    print(
        f"open-loop match 100% ({{len(rows)}} steps), "
        f"brake onset t={{float(brake_row['simulation_time']):.3f}}s data_age_ms={{age:.0f}}"
    )


if __name__ == "__main__":
    main()
'''


def _write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _git_commit() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=REPO_ROOT,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
