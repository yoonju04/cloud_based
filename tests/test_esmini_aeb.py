import os
import xml.etree.ElementTree as ET

import pytest

from sim_stack.esmini_aeb import esmini_home, run_isolated, scenario_xosc


def test_capsule_scenario_puts_lead_ahead_and_ego_under_external_control():
    root = ET.fromstring(scenario_xosc(cut_in_distance_m=12.0))
    assert root.find("RoadNetwork/LogicFile").get("filepath") == "e6mini.xodr"
    ego = next(obj for obj in root.iter("ScenarioObject") if obj.get("name") == "Ego")
    assert ego.find(".//Property[@name='esminiController']").get("value") == "ExternalController"
    s_values = sorted(float(p.get("s")) for p in root.iter("LanePosition"))
    assert s_values[1] - s_values[0] == pytest.approx(12.0 + 4.5)
    brake = root.find(".//Event[@name='hard_brake']//SpeedActionDynamics")
    assert brake.get("dynamicsDimension") == "rate" and float(brake.get("value")) == 6.0


@pytest.mark.skipif(esmini_home() is None, reason="ESMINI_HOME 없음")
def test_esmini_reproduces_the_collision_and_reference_planning_avoids_it():
    buggy = run_isolated(planning="buggy")
    reference = run_isolated(planning="reference")
    assert buggy.failure_time_s == pytest.approx(12.4)
    assert reference.failure_time_s is None
    assert buggy.manifest["simulator"].startswith("esmini")
    assert {m["topic"] for m in buggy.messages} >= {"perception.lead_distance_m", "planning.target_decel_mps2", "requirement.collision"}
