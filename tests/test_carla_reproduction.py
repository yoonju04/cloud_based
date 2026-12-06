import json
import shutil

import pytest

from carla_capture.extract import default_run_dir
from p1_investigation.carla_reproduction import CarlaReproductionAgent
from sim_stack.esmini_aeb import esmini_home


def _ticks(switch_t, reason="tracking_divergence", end=30.0):
    rows = []
    t = 0.0
    while t <= end + 1e-9:
        active = "mpc" if switch_t is None or t < switch_t - 1e-9 else "lqr"
        rows.append({"t": round(t, 2), "lane_offset_m": 0.7 if active == "lqr" else 0.01, "tracking_error_m": 0.01,
                     "active_controller": active, "supervisor_reason": reason if active == "lqr" else None})
        t += 0.05
    return rows


def _run(tmp_path, carla_switch=22.35, friction=0.8):
    for name in ("map.xodr",):
        (tmp_path / name).write_text("<OpenDRIVE/>", encoding="utf-8")
    (tmp_path / "map.json").write_text(json.dumps({"ego_route": [{"x": i, "y": 0} for i in range(20)]}), encoding="utf-8")
    (tmp_path / "poses.json").write_text(json.dumps({"vehicles": [], "samples": []}), encoding="utf-8")
    (tmp_path / "manifest.json").write_text(json.dumps({"run_id": "r", "fault_mode": "drift", "fault_start_s": 20.0,
                                                        "tire_friction_scale": friction}), encoding="utf-8")
    (tmp_path / "module_ticks.jsonl").write_text("".join(json.dumps(r) + "\n" for r in _ticks(carla_switch)), encoding="utf-8")
    return tmp_path


class FakeRunner:
    def __init__(self, switches):
        self.switches = switches
        self.calls = []

    def __call__(self, run_dir, fault, tyre_scale=1.0):
        key = "none" if fault == "none" else ("tyre" if tyre_scale != 1.0 else "fault")
        self.calls.append(key)
        return {"ticks": _ticks(self.switches[key]), "plant": "test plant", "geometry_source": "stack defaults"}


def test_sample_without_road_or_poses_is_blocked_and_asks_sil():
    report = CarlaReproductionAgent("unused", runner=FakeRunner({})).run(default_run_dir(), failure_time_s=41.05)
    assert report.verdict == "blocked"
    assert [r["topic"] for r in report.requests] == ["run.map.xodr", "run.poses.json"]
    assert [s.tool for s in report.steps] == ["inspect_run", "request_inputs"]


def test_same_switch_within_tolerance_is_reproduced(tmp_path):
    runner = FakeRunner({"fault": 22.3})
    report = CarlaReproductionAgent("unused", runner=runner).run(_run(tmp_path))
    assert report.verdict == "reproduced"
    assert runner.calls == ["fault"]
    assert report.comparison["switch_shift_s"] == pytest.approx(-0.05)


def test_shifted_failure_triggers_baseline_and_tyre_checks(tmp_path):
    runner = FakeRunner({"fault": 24.0, "none": None, "tyre": 22.6})
    report = CarlaReproductionAgent("unused", runner=runner).run(_run(tmp_path))
    assert report.verdict == "reproduced_shifted"
    assert runner.calls == ["fault", "none", "tyre"]
    tools = [s.tool for s in report.steps]
    assert tools == ["inspect_run", "rerun_on_esmini", "compare", "rerun_without_fault", "rerun_with_tyre_scale", "explain_gap"]
    assert "마찰 차이가 시점 차이의 큰 몫" in report.steps[4].summary
    assert any("타이어 마찰 0.8배" in gap for gap in report.gaps)


@pytest.mark.skipif(esmini_home() is None, reason="ESMINI_HOME 없음")
def test_agent_reruns_a_carla_shaped_run_on_esmini(tmp_path):
    from tests.carla_like_run import build

    run = build(tmp_path / "run")
    report = CarlaReproductionAgent(str(esmini_home())).run(run)
    assert report.verdict == "reproduced"
    assert report.comparison["same_reason"]
    shutil.rmtree(run, ignore_errors=True)
