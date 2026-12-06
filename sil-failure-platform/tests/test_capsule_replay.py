"""Capsule build, A2A expansion, replay, and the no-oracle boundary."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

from evaluation.scenario_runner import run_logical_scenario
from our_product.capsule_builder import build_capsule
from our_product.evidence_agent import ranked_causes
from our_product.signal_analyzer import analyze
from our_product.verification import verify_capsule

PLATFORM = Path(__file__).resolve().parents[1]


def test_failing_log_builds_revision_2_and_replays(tmp_path):
    bundle = run_logical_scenario(delay_ms=250, name="capsule-source", mode="logical-stale", seed=147)
    capsule = build_capsule(bundle, tmp_path, run_id="147")
    required = [
        "manifest.json",
        "planning_inputs.parquet",
        "perception_trace.parquet",
        "execution_timeline.json",
        "initial_state.json",
        "failure_assertion.json",
        "replay_test.py",
        "investigation_report.json",
        "evidence/timing_plot.png",
    ]
    for relative in required:
        assert (capsule / relative).is_file(), relative
    manifest = json.loads((capsule / "manifest.json").read_text(encoding="utf-8"))
    assertion = json.loads((capsule / "failure_assertion.json").read_text(encoding="utf-8"))
    report = json.loads((capsule / "investigation_report.json").read_text(encoding="utf-8"))
    assert manifest["revision"] == 2
    assert manifest["seed"] == 147
    assert assertion["root_cause"] is None
    assert assertion["observed"]["collision"] is True
    assert report["root_cause"] is None
    assert any(item["action"] == "a2a_request" for item in report["a2a_history"])
    assert "stale input" in report["conclusion"]
    verified = verify_capsule(capsule, nominal_trajectory=run_logical_scenario(delay_ms=0).trajectory)
    assert (capsule / "evidence" / "braking_comparison.png").is_file()
    assert verified["open_loop"]["match"] is True
    assert verified["open_loop"]["max_abs_accel_error"] == 0.0
    assert verified["closed_loop_replay"]["collision"] is True
    assert verified["counterfactual"]["verdict"] == "PASS"
    assert verified["counterfactual"]["min_gap_m"] > 1.5
    assert verified["cause_isolated"] is True
    completed = subprocess.run([sys.executable, str(capsule / "replay_test.py")], check=False, capture_output=True, text=True)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "100%" in completed.stdout


def test_product_sources_do_not_name_the_oracle():
    product = PLATFORM / "our_product"
    for path in product.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "failure_oracle" not in text
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            for name in names:
                assert "failure_oracle" not in name
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import our_product.capsule_builder, our_product.verification, "
                "our_product.replay_engine, our_product.signal_analyzer, our_product.evidence_agent, sys; "
                "assert 'evaluation.failure_oracle' not in sys.modules"
            ),
        ],
        cwd=PLATFORM,
        check=False,
        capture_output=True,
        text=True,
    )
    assert probe.returncode == 0, probe.stderr


def test_mismatched_planning_outputs_are_not_blamed_on_perception():
    bundle = run_logical_scenario(delay_ms=0, name="fresh-for-tamper")
    tampered = []
    for record in bundle.records:
        row = json.loads(json.dumps(record))
        if row.get("module") == "planning" and row.get("event") == "consume":
            row["output_payload"] = {"target_acceleration": -1.0, "emergency_braking": False}
            row["data_age_ms"] = 0
        if row.get("module") == "perception":
            row["execution_start"] = row.get("simulation_time")
            row["execution_end"] = row.get("simulation_time")
        tampered.append(row)
    analysis = analyze(tampered)
    causes = ranked_causes(analysis)
    assert causes[0]["module"] == "planning"
    assert causes[0]["status"] == "supported"
    perception = next(item for item in causes if item["module"] == "perception")
    assert perception["status"] == "rejected"
