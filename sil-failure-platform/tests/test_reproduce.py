"""From a CARLA record to the same collision here, and to the conditions that caused it."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from fidelity import agent, cli
from fidelity.realism import LOCAL, SIL
from fidelity.reproduce import CONDITIONS, Lab, investigate, load, measure
from fidelity.run import run
from fidelity.scenarios import BUILDERS, build

HAS_ESMINI = Path(os.environ.get("ESMINI_LIB_PATH", "") or "missing").is_file()
ESMINI = pytest.mark.skipif(not HAS_ESMINI, reason="ESMINI_LIB_PATH not set")
# The straight-road calculation hits the cutting-in car 0.2 s late, outside the tolerance. It is not a simulator.
CASES = [pytest.param("cut_in", "esmini", marks=ESMINI), pytest.param("hidden_stopped_car", "esmini", marks=ESMINI), ("hidden_stopped_car", "python")]
NEEDED = {"cut_in": ["brake"], "hidden_stopped_car": ["sight", "sensor", "brake"]}


def record(key):
    return load(cli.RECORDS / f"{key}_carla_sil.json")


@pytest.mark.parametrize("key", sorted(BUILDERS))
def test_conditions_are_measured_from_the_record_not_from_its_settings(key):
    rec = record(key)
    rec["realism"] = {"position_noise_m": rec["realism"]["position_noise_m"]}
    m = measure(rec)
    assert m.lidar_hz == 10.0
    assert m.brake_dead_time_s == pytest.approx(SIL.brake_dead_time_s, abs=0.026)
    assert m.brake_jerk_mps3 == pytest.approx(SIL.brake_jerk_mps3, rel=0.1)
    assert 6.5 < m.braking_mps2 < 7.6 and m.brake_fit_error_mps < 0.3


def test_another_brake_is_measured_as_another_brake():
    from dataclasses import asdict, replace

    slow = replace(SIL, brake_dead_time_s=0.3, brake_jerk_mps3=12.0, friction_g=0.6)
    m = measure(run(build("cut_in"), slow, "python").to_dict())
    assert (m.brake_dead_time_s, m.braking_mps2) == (0.3, pytest.approx(0.6 * 9.81, abs=0.1))
    assert m.brake_jerk_mps3 == pytest.approx(12.0, rel=0.05) and asdict(m)["lidar_hz"] == 10.0


@pytest.mark.parametrize("key, backend", CASES)
def test_the_carla_collision_is_reproduced_and_explained(key, backend):
    found = investigate(Lab(record(key), backend))
    assert found["local"]["verdict"] == "PASS"
    assert found["reproduction"]["reproduced"] and abs(found["reproduction"]["contact_shift_s"]) <= 0.05
    assert found["needed"] == NEEDED[key]


def test_only_failures_are_accepted(tmp_path, capsys):
    path = tmp_path / "pass.json"
    path.write_text(json.dumps(run(build("cut_in"), LOCAL, "python").to_dict()), encoding="utf-8")
    with pytest.raises(ValueError, match="no failure to reproduce"):
        load(path)
    assert cli.main(["reproduce", str(path), "--backend", "python", "--no-llm"]) == 2


def scripted(turns):
    """A model that makes the given calls, one per turn."""
    turns, seen = iter(turns), []

    def post(body, key):
        seen.append(body["messages"][-1])
        name, args = next(turns)
        return {"choices": [{"message": {"role": "assistant", "tool_calls": [
            {"id": "c", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}}]}

    post.seen = seen
    return post


RUNS = [("run_local", {}), ("reproduce", {}), *(("remove_condition", {"condition": c}) for c in CONDITIONS)]
TEXT = {"what_happened": "a", "why_local_passed": "b", "look_at_next": "c"}


def test_the_model_must_run_everything_before_it_judges():
    good = {"reproduced": True, "needed_conditions": ["brake", "sight", "sensor"]}
    post = scripted([("judge", good), *RUNS, ("explain", TEXT), ("judge", good), ("explain", TEXT)])
    found = agent.work(Lab(record("hidden_stopped_car"), "python"), key="k", post=post)
    assert "아직 하지 않은 실행" in post.seen[1]["content"] and "judge를 먼저" in post.seen[7]["content"]
    assert "재현됨" in post.seen[8]["content"]
    assert found["agent"]["agrees_with_numbers"] and "주의" not in agent.report(found)


def test_a_wrong_verdict_does_not_replace_the_numbers():
    wrong, right = ({"reproduced": True, "needed_conditions": c} for c in (["sensor"], list(CONDITIONS)))
    found = agent.work(Lab(record("hidden_stopped_car"), "python"), key="k", post=scripted([*RUNS, ("judge", wrong), ("judge", right), ("explain", TEXT)]))
    assert found["needed"] == list(CONDITIONS) and not found["agent"]["agrees_with_numbers"]
    assert "숫자가 맞다" in agent.report(found)


def test_without_a_key_the_numbers_are_still_there(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "OUT", tmp_path)
    assert cli.main(["reproduce", "hidden_stopped_car", "--backend", "python", "--no-llm"]) == 0
    assert "없으면 충돌이 사라지는 조건: 가려짐, 라이다 주기와 노이즈, 브레이크 반응" in capsys.readouterr().out
    assert json.loads((tmp_path / "reproduced_hidden_stopped_car_carla_sil.json").read_text(encoding="utf-8"))["needed"] == list(CONDITIONS)
