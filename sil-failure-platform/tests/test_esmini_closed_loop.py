"""esmini drives the lead car; the stack drives the ego car. Needs ESMINI_LIB_PATH."""

from __future__ import annotations

import pytest

from adapters.esmini_adapter import EsminiAdapter, esmini_library_path
from adapters.kinematics import step_kinematics
from evaluation.failure_oracle import judge
from runtime.simulation import initial_state, run_logical

pytestmark = pytest.mark.skipif(esmini_library_path() is None, reason="ESMINI_LIB_PATH not set")


def test_lead_follows_the_storyboard_and_ego_follows_the_stack():
    adapter = EsminiAdapter()
    assert adapter.detail == "esmini-closed-loop"
    state = adapter.reset(initial_state(adapter.params))
    plant = state
    for _ in range(240):
        state = adapter.step(-1.0, 0.025)
        plant = step_kinematics(plant, -1.0, lead_brake_time_s=adapter.params.lead_brake_time_s,
                                lead_decel_mps2=adapter.params.lead_decel_mps2, dt_s=0.025)
    adapter.close()
    assert state.lead_v == 0.0  # the storyboard's brake action ran to a stop
    assert abs(state.lead_x - plant.lead_x) < 0.5  # esmini triggers one tick later than the Python plant
    assert state.ego_x == pytest.approx(plant.ego_x)  # the ego position is the stack's, reported to esmini


def test_logical_runs_on_esmini_keep_the_local_pass():
    params = EsminiAdapter().params
    bundle = run_logical(params, delay_ms=0, backend="esmini", simulator="test")
    assert "esmini-closed-loop" in bundle.simulator
    assert judge(bundle)["verdict"] == "PASS"
