"""Planner, plant, and backend contracts that do not need a wall clock."""

from __future__ import annotations

import math

import pytest

from adapters.carla_adapter import CARLA_IMPORT_HELP, CarlaAdapter
from adapters.esmini_adapter import EsminiAdapter
from adapters.scenario import parse_xosc
from autonomy.control import LongitudinalPID
from autonomy.interfaces import ObjectState, PlanningInput, PlanningOutput
from autonomy.perception import perceive
from autonomy.planning import AEB_DECEL_MPS2, TTC_THRESHOLD_S, plan, time_to_collision
from evaluation.failure_oracle import judge
from evaluation.scenario_runner import run_logical_scenario


def test_interfaces_round_trip():
    original = PlanningInput(
        timestamp=1.25,
        ego_velocity=16.67,
        object_state=ObjectState(timestamp=1.2, sequence_id=101, distance=20.0, relative_velocity=-4.0),
    )
    restored = PlanningInput.from_dict(original.to_dict())
    assert restored == original
    output = PlanningOutput(target_acceleration=-7.5, emergency_braking=True)
    assert PlanningOutput.from_dict(output.to_dict()) == output


def test_ttc_definition_and_latch():
    assert time_to_collision(20.0, -10.0) == pytest.approx(2.0)
    assert math.isinf(time_to_collision(20.0, 1.0))
    state = ObjectState(timestamp=3.9, sequence_id=100, distance=18.0, relative_velocity=-12.0)
    first, memory = plan(PlanningInput(timestamp=3.9, ego_velocity=16.67, object_state=state), None)
    assert first.emergency_braking is True
    assert first.target_acceleration == pytest.approx(-AEB_DECEL_MPS2)
    # A later sample whose TTC has recovered must stay latched while ego is still fast.
    recovered = ObjectState(timestamp=4.2, sequence_id=110, distance=12.0, relative_velocity=-2.0)
    second, memory = plan(PlanningInput(timestamp=4.2, ego_velocity=10.0, object_state=recovered), memory)
    assert second.emergency_braking is True
    stopped, _memory = plan(PlanningInput(timestamp=6.0, ego_velocity=0.0, object_state=recovered), memory)
    assert stopped.emergency_braking is False
    assert TTC_THRESHOLD_S == pytest.approx(1.70)


def test_pid_commands_emergency_decel_on_the_requesting_tick():
    pid = LongitudinalPID()
    command = pid.step(-7.5, 0.0, 0.025)
    assert command.acceleration == pytest.approx(-7.5)
    assert command.brake == pytest.approx(1.0)
    assert command.throttle == 0.0


def test_perception_distance_is_geometric():
    estimated = perceive(0.0, 16.67, 32.0, 10.0, 1.0, 100, intensity="light")
    assert estimated.distance == pytest.approx(32.0)
    assert estimated.relative_velocity == pytest.approx(10.0 - 16.67)
    assert estimated.sequence_id == 100


def test_xosc_parameters_match_the_scenario_contract():
    params = parse_xosc()
    assert params.ego_speed_mps == pytest.approx(16.67)
    assert params.lead_gap_m == pytest.approx(32.0)
    assert params.lead_speed_mps == pytest.approx(16.67)
    assert params.lead_decel_mps2 == pytest.approx(6.5)
    assert params.lead_brake_time_s == pytest.approx(2.0)
    assert params.aeb_decel_mps2 == pytest.approx(7.5)


def test_fresh_logical_run_passes_with_margin():
    bundle = run_logical_scenario(delay_ms=0, name="fresh")
    verdict = judge(bundle)
    assert verdict["verdict"] == "PASS"
    assert bundle.collision_time_s is None
    assert bundle.min_gap_m > 2.0
    assert bundle.min_ttc_s > 0.6
    assert bundle.brake_onset_s is not None and bundle.brake_onset_s < 4.0


def test_pipeline_age_50ms_still_passes():
    bundle = run_logical_scenario(delay_ms=50, name="pipeline")
    verdict = judge(bundle)
    assert verdict["verdict"] == "PASS"
    assert bundle.min_gap_m > 1.5


def test_stale_250ms_collides():
    bundle = run_logical_scenario(delay_ms=250, name="stale")
    verdict = judge(bundle)
    assert verdict["verdict"] == "FAIL"
    assert verdict["collision"] is True
    assert bundle.min_gap_m < -0.5
    assert bundle.collision_time_s is not None
    assert 5.0 < bundle.collision_time_s < 7.0
    ages = [row["data_age_ms"] for row in bundle.planning_rows]
    assert _contains(ages, [50, 100, 150])


def test_esmini_fallback_without_a_library(monkeypatch):
    monkeypatch.delenv("ESMINI_LIB_PATH", raising=False)
    adapter = EsminiAdapter()
    assert "kinematic" in adapter.detail
    state = adapter.reset(adapter.state)
    stepped = adapter.step(0.0, 0.025)
    assert stepped.sim_ms == state.sim_ms + 25
    assert adapter.esmini_steps == 0


def test_esmini_object_state_matches_v3_12_1_fields():
    from adapters.esmini_adapter import EsminiObjectState

    names = [name for name, _ctype in EsminiObjectState._fields_]
    assert names[:3] == ["id", "model_id", "ctrl_type"]
    assert "s" in names and "speed" in names and "laneId" in names
    assert names.index("s") < names.index("speed")


def test_carla_missing_explains_how_to_recover():
    adapter = CarlaAdapter(allow_mock=False)
    with pytest.raises(ImportError, match="carla"):
        adapter.connect()
    assert "CARLA_0.9.15" in CARLA_IMPORT_HELP
    mock = CarlaAdapter(allow_mock=True)
    mock.connect()
    state = mock.reset(mock._kinematic.state)
    mock.step(0.0, 0.025)
    assert mock.tick_count == 1
    assert state.ego_v > 0.0


def _contains(values, needle) -> bool:
    for index in range(len(values) - len(needle) + 1):
        if list(values[index : index + len(needle)]) == needle:
            return True
    return False
