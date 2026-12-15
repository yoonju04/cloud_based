"""A car left in CARLA by a run that was cut off must not block every later run. CARLA itself is faked."""

import types

import pytest

from handoff.xsim import carla_world
from handoff.xsim.carla_world import CarlaXWorld, SpawnBlocked


class Actor:
    def __init__(self, world, i, type_id):
        self.world, self.id, self.type_id = world, i, type_id

    def destroy(self):
        self.world.actors.remove(self)
        return True


class World:
    """One parking spot: a car can be placed only when no vehicle is there (or never, when stuck)."""

    def __init__(self, left=(), stuck=False):
        self.stuck = stuck
        self.actors = [Actor(self, i, kind) for i, kind in enumerate(left, 1)]
        self.settings = types.SimpleNamespace(synchronous_mode=False, fixed_delta_seconds=None)

    def get_actors(self):
        return list(self.actors)

    def try_spawn_actor(self, _bp, _pose):
        if self.stuck or any(a.type_id.startswith("vehicle.") for a in self.actors):
            return None
        self.actors.append(Actor(self, 99, "vehicle.lincoln.mkz_2017"))
        return self.actors[-1]

    def tick(self):
        pass

    def wait_for_tick(self, _seconds):
        pass

    def get_map(self):
        return types.SimpleNamespace(name="Carla/Maps/Town04_Opt")

    def get_settings(self):
        return self.settings

    def apply_settings(self, settings):
        self.settings = settings


@pytest.fixture
def carla(monkeypatch):
    """CARLA with one world, and the world each reload gives. It has no batch command, so actors are destroyed one by one."""
    def use(first, *reloaded):
        worlds = list(reloaded)
        client = types.SimpleNamespace(set_timeout=lambda s: None, get_world=lambda: first, reload_world=lambda: worlds.pop(0), left=worlds)
        monkeypatch.setitem(__import__("sys").modules, "carla", types.SimpleNamespace(Client=lambda host, port: client))
        monkeypatch.setattr(CarlaXWorld, "pose", lambda self, s, lateral, dz=0.0: None)
        monkeypatch.setattr(CarlaXWorld, "_build", lambda self: setattr(self, "ego", self._spawn(None, 0.0, 0.0)))
        return client
    return use


def test_a_sweep_removes_leftovers_and_keeps_the_map(carla):
    world = World(left=("vehicle.tesla.model3", "sensor.camera.rgb", "traffic.traffic_light"))
    world.settings.synchronous_mode = True
    carla(world)
    swept = carla_world.sweep(world)
    assert (swept["vehicle"], swept["sensor"], swept["removed"], swept["left"]) == (1, 1, 2, 0)
    assert [a.type_id for a in world.actors] == ["traffic.traffic_light"] and not world.settings.synchronous_mode


def test_a_blocked_spot_is_swept_and_gets_a_fresh_map_once(carla):
    old, fresh = World(left=("vehicle.tesla.model3",)), World()
    client = carla(old, fresh)
    run = CarlaXWorld(None)
    assert old.actors == [] and client.left == []
    assert run.world is fresh and run.ego in fresh.actors and fresh.settings.synchronous_mode
    assert "1대" in run.notes["world_reset"]


def test_the_run_fails_with_the_reason_when_a_fresh_map_does_not_help(carla):
    last = World(stuck=True)
    carla(World(stuck=True), last)
    with pytest.raises(SpawnBlocked, match="막혀"):
        CarlaXWorld(None)
    assert not last.settings.synchronous_mode  # CARLA is left running freely


def test_closing_twice_removes_the_cars_of_the_run_once(carla):
    world = World()
    carla(world)
    run = CarlaXWorld(None)
    run.close()
    run.close()
    assert world.actors == [] and not world.settings.synchronous_mode
