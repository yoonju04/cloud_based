from adapters.kinematic_adapter import KinematicWorld
from evaluation.failure_oracle import assess
from our_product.latency_report import compare, percentile, summarise
from runtime.process_runtime import run_measured


def test_percentile_interpolates():
    assert percentile([1, 2, 3, 4], 0.5) == 2.5
    assert percentile([], 0.5) is None


def test_measured_runtime_stamps_real_process_timing():
    run = run_measured(KinematicWorld(), duration=2.0)
    assert run["perception"] and run["planning"] and run["commands"]
    first = run["perception"][5]
    assert first["receive_time"] >= first["publish_time"] >= first["execution_start"]
    plan = run["planning"][5]
    assert plan["execution_end"] >= plan["execution_start"]
    assert plan["consumed_message_id"].startswith("P")
    run["assertion"] = assess(run["truth"])
    summary = summarise({"label": "t", "runs": [run]})
    rows = {m["key"]: m for m in summary["metrics"]}
    assert rows["perception_latency_ms"]["n"] > 10
    assert rows["planning_execution_ms"]["p50"] < 40
    assert "| 지표 |" in compare([summary])
