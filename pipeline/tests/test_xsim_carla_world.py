"""A car left in CARLA by a run that was cut off must not block every later run. CARLA itself is faked."""

import types
from fnmatch import fnmatch

import pytest

from handoff.xsim import carla_world
from handoff.xsim.carla_world import CarlaXWorld, SpotTaken


class Actor:
    def __init__(self, world, i, kind):
        self.world, self.id, self.kind = world, i, kind

    def destroy(self):
        self.world.actors.remove(self)
        return True


class World:
    """One parking spot: a car can be placed only when no vehicle is there (or never, when stuck)."""

    def __init__(self, left=(), stuck=False):
        self.actors, self.stuck, self.ticks = [], stuck, 0
        for i, kind in enumerate(left, 1):
            self.actors.append(Actor(self, i, kind))
        self.settings = types.SimpleNamespace(synchronous_mode=False, fixed_delta_seconds=None)

    def get_actors(self):
        found = list(self.actors)
        return types.SimpleNamespace(filter=lambda pattern: [a for a in found if fnmatch(a.kind, pattern)])

    def try_spawn_actor(self, _bp, _pose):
        if self.stuck or any(a.kind.startswith("vehicle.") for a in self.actors):
            return None
        self.actors.append(Actor(self, 99, "vehicle.lincoln.mkz_2017"))
        return self.actors[-1]

    def tick(self):
        self.ticks += 1

    def get_map(self):
        return types.SimpleNamespace(name="Carla/Maps/Town04_Opt")

    def get_settings(self):
        return self.settings

    def apply_settings(self, settings):
        self.settings = settings


@pytest.fixture
def carla(monkeypatch):
    def use(first, *reloaded):
        worlds = list(reloaded)
        client = types.SimpleNamespace(set_timeout=lambda s: None, get_world=lambda: first, reload_world=lambda: worlds.pop(0), left=worlds)
        monkeypatch.setitem(__import__("sys").modules, "carla", types.SimpleNamespace(Client=lambda host, port: client))
        monkeypatch.setattr(CarlaXWorld, "pose", lambda self, s, lateral, dz=0.0: None)
        monkeypatch.setattr(CarlaXWorld, "_build", lambda self: setattr(self, "ego", self._spawn(None, 0.0, 0.0)))
        return client
    return use


def test_cars_of_a_run_that_was_cut_off_are_removed(carla):
    world = World(left=("vehicle.tesla.model3", "sensor.camera.rgb", "traffic.traffic_light"))
    carla(world)
    run = CarlaXWorld(None)
    assert [a.kind for a in world.actors] == ["traffic.traffic_light", "vehicle.lincoln.mkz_2017"]  # the map's own actors stay
    assert run.ego.id == 99 and world.settings.synchronous_mode


def test_a_spot_that_stays_blocked_gets_a_fresh_map_once(carla):
    fresh = World()
    client = carla(World(stuck=True), fresh)
    run = CarlaXWorld(None)
    assert run.world is fresh and run.ego in fresh.actors and fresh.settings.synchronous_mode and client.left == []


def test_the_run_fails_with_the_reason_when_a_fresh_map_does_not_help(carla):
    last = World(stuck=True)
    carla(World(stuck=True), last)
    with pytest.raises(SpotTaken, match="막혀"):
        CarlaXWorld(None)
    assert not last.settings.synchronous_mode  # CARLA is left running freely, as it was found


def test_own_cars_are_never_removed():
    world = World(left=("vehicle.tesla.model3", "vehicle.lincoln.mkz_2017"))
    assert carla_world.clear_leftovers(world, [world.actors[1]]) == 1
    assert [a.id for a in world.actors] == [2]
