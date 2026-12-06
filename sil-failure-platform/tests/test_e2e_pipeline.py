"""End-to-end demo: local pass, SIL fail, capsule, replay, counterfactual."""

from __future__ import annotations

from sil_platform.pipeline import STEP_LINES, demo_e2e


def test_demo_e2e_four_steps(tmp_path):
    result = demo_e2e(backend="kinematic", output_root=tmp_path / "artifacts", verbose=False, run_id="147")
    assert result["lines"] == STEP_LINES
    assert result["local_judge"]["verdict"] == "PASS"
    assert result["local"].min_gap_m > 1.5
    assert result["sil_judge"]["collision"] is True
    assert result["sil"].max_data_age_ms >= 150
    assert "workload" in result["sil"].mode
    capsule = result["capsule_dir"]
    for name in (
        "manifest.json",
        "planning_inputs.parquet",
        "perception_trace.parquet",
        "execution_timeline.json",
        "initial_state.json",
        "failure_assertion.json",
        "replay_test.py",
        "investigation_report.json",
        "evidence/timing_plot.png",
        "evidence/braking_comparison.png",
    ):
        assert (capsule / name).is_file()
    verified = result["verified"]
    assert verified["open_loop"]["match"] is True
    assert verified["closed_loop_replay"]["verdict"] == "FAIL"
    assert verified["counterfactual"]["verdict"] == "PASS"
    assert verified["cause_isolated"] is True
