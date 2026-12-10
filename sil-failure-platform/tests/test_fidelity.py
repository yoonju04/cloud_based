"""Two scenarios, one stack: the ideal setup passes and the realistic setup hits the car."""

from __future__ import annotations

import os
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import fake_carla

from fidelity import cli, world_carla
from fidelity.cli import strongest_braking
from fidelity.openscenario import FOLDER, render
from fidelity.realism import LOCAL, SIL, SINGLE, BrakeActuator
from fidelity.run import run
from fidelity.scenarios import BUILDERS, DT_S, build
from fidelity.world import Car, in_sight
from fidelity.world_carla import CarlaWorld

KEYS = sorted(BUILDERS)
HAS_ESMINI = Path(os.environ.get("ESMINI_LIB_PATH", "") or "missing").is_file()


@pytest.mark.parametrize("key", KEYS)
def test_local_passes_with_room_and_sil_hits(key):
    local = run(build(key), LOCAL, "python")
    assert local.verdict == "PASS" and local.min_gap_m > 3.0
    failures = [run(build(key), SIL, "python", seed=s).verdict == "FAIL" for s in range(10)]
    assert sum(failures) >= 7


def test_hidden_car_is_missed_because_it_is_hidden():
    sc = build("hidden_stopped_car")
    sil = run(sc, SIL, "python")
    assert sil.first_seen_s["Stopped"] > 2.0 and run(sc, LOCAL, "python").first_seen_s["Stopped"] == 0.0
    see_through = [run(sc, replace(SIL, line_of_sight=False), "python", seed=s).verdict for s in range(10)]
    assert see_through == ["PASS"] * 10


def test_line_of_sight():
    ego, lead, hidden = Car(0, 0, 0), Car(20, 0, 0, x=20), Car(40, 0, 0, x=40)
    assert in_sight(ego, lead, [lead, hidden]) and not in_sight(ego, hidden, [lead, hidden])
    lead.y = 3.5
    assert in_sight(ego, hidden, [lead, hidden])


def test_brake_waits_then_builds_up():
    brake = BrakeActuator(SIL, DT_S)
    out = [brake.request(-7.5) for _ in range(40)]
    assert out[:6] == [0.0] * 6 and out[6] == pytest.approx(-0.5)
    assert out[-1] == pytest.approx(-7.5) and brake.on_road(-9.0) == pytest.approx(-0.8 * 9.81)


def test_local_level_adds_nothing():
    assert BrakeActuator(LOCAL, DT_S).request(-7.5) == -7.5
    assert all(single != SIL for single in SINGLE.values())


@pytest.mark.parametrize("key", KEYS)
def test_committed_openscenario_files_match_the_definition(key):
    assert (FOLDER / f"{key}.xosc").read_text(encoding="utf-8") == render(build(key))


@pytest.mark.skipif(not HAS_ESMINI, reason="ESMINI_LIB_PATH not set")
@pytest.mark.parametrize("key", KEYS)
def test_on_esmini(key):
    local = run(build(key), LOCAL, "esmini")
    assert local.simulator == "esmini" and local.verdict == "PASS" and local.min_gap_m > 3.0
    assert sum(run(build(key), SIL, "esmini", seed=s).verdict == "FAIL" for s in range(10)) >= 7


@pytest.mark.parametrize("key", KEYS)
@pytest.mark.parametrize("realism", [LOCAL, SIL], ids=["local", "sil"])
def test_carla_adapter_logic_against_a_fake_server(key, realism):
    """Geometry, control hand-over, lidar visibility and clean-up. Says nothing about real CARLA physics."""
    sc = build(key)
    world = CarlaWorld(sc, DT_S, realism, carla=fake_carla)
    ego, others = world.cars()
    for spec in sc.others:
        car = others[spec.name]
        assert car.s - ego.s - 4.5 == pytest.approx(spec.ahead_m, abs=0.6)
        assert car.lateral == pytest.approx(spec.lateral_m, abs=0.1)
    server = fake_carla.Client.shared
    result = run(sc, realism, "carla", world=world)
    reference = run(sc, realism, "python")
    assert result.verdict == reference.verdict
    assert result.brake_request_s == pytest.approx(reference.brake_request_s, abs=0.2)
    # The fake car leaves the factory able to stop at 5 m/s^2, like the first real run.
    # Its tyres would stop at 20 m/s^2 when slow; no setup may exceed the road it states.
    road = (realism.friction_g or 0.93) * 9.81
    assert 7.0 < strongest_braking(result) < road * 1.06
    assert all(abs(t["cars"][o.name]["lateral"] - o.lateral_at(t["t"])) < 0.4 for t in result.ticks for o in sc.others)
    assert not any(a.alive for a in server.actors) and server.settings.synchronous_mode is False


@pytest.mark.parametrize("curve", [lambda f: 5.9 * f, lambda f: 7.1 + 3.7 * f, lambda f: 3.0 * f, lambda f: 11.0 * f ** 0.5], ids=["linear", "offset", "weak", "root"])
def test_tyres_are_fitted_whatever_the_friction_curve(curve, monkeypatch):
    """Two CARLA points do not give the curve, so the grip is measured. `offset` passes through both points."""
    monkeypatch.setattr(fake_carla, "GRIP", curve)
    monkeypatch.setattr(world_carla, "_FRICTION", {})
    for realism, road in ((SIL, 0.8), (LOCAL, 0.93)):
        result = run(build("cut_in"), realism, "carla", world=CarlaWorld(build("cut_in"), DT_S, realism, carla=fake_carla))
        assert result.notes["grip_tests_friction_fast_slow"][-1][2] == pytest.approx(road * 9.81, rel=0.05)
        assert strongest_braking(result) < road * 9.81 * 1.06
        assert result.verdict == ("FAIL" if realism is SIL else "PASS")


def test_sweep_on_one_server_survives_a_crash(tmp_path, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "carla", fake_carla)
    monkeypatch.setattr(cli, "OUT", tmp_path)
    real, calls = cli.run, []

    def flaky(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("time-out of 60000ms")
        return real(*args, **kwargs)

    monkeypatch.setattr(cli, "run", flaky)
    assert cli.main(["sweep", "cut_in", "--backend", "carla", "--seeds", "2"]) == 0
    out = capsys.readouterr().out
    assert "crashed: time-out" in out and "12.0" in out.split("부딪힌 값:")[1]
    assert len(list((tmp_path / "sweep_cut_in_carla").glob("*.json"))) == 8 * 3 - 1
    assert not any(a.alive for a in fake_carla.Client.shared.actors)


@pytest.mark.parametrize("road_m, expected", [(300, 260), (200, 180), (100, None)])
def test_route_is_found_away_from_the_spawn_points(road_m, expected):
    """As on Town04_Opt: the only spawn point stands 50 m before the end of a good road."""

    class Road(fake_carla.Waypoint):
        @property
        def is_junction(self):
            return self.s >= road_m

        def next(self, d):
            return [Road(self.s + d)]

    town = SimpleNamespace(name="T", get_spawn_points=lambda: [fake_carla.Transform()], get_waypoint=lambda loc: Road(road_m - 50.0),
                           generate_waypoints=lambda d: [Road(float(s)) for s in range(0, road_m, int(d))])
    if expected is None:
        with pytest.raises(RuntimeError, match="no nearly straight"):
            world_carla.find_route(town)
    else:
        assert len(world_carla.find_route(town)) == expected
